"""Scalable OD-to-TAZ batch processing pipeline.

Key optimization:
Never geocodes individual OD rows independently.
1. Streams rows in chunks.
2. Normalizes and deduplicates all Origin + Destination strings.
3. Checks persistent GeocodingCache and resolves only unique cache misses.
4. Spatially assigns each unique resolved location against the isolated TAZDataset.
5. Maps results back to all original OD records via bulk_create.
"""
from __future__ import annotations

import logging
import time
from collections import Counter
from pathlib import Path
from typing import Dict, Iterator, List, Tuple

import pandas as pd
from django.conf import settings
from django.db import transaction
from django.utils import timezone

from apps.geo_engine.normalizer import normalize_text
from apps.geo_engine.resolver import LocationResolver
from apps.geo_engine.spatial_assigner import AssignmentResult, SpatialTAZAssigner
from apps.taz.models import TAZBoundary

from .models import MappingResult, ODRecord, ODUpload

logger = logging.getLogger(__name__)


def inspect_od_file(file_path: str, file_format: str, sheet_name: str = "") -> Dict:
    """Read column names, preview rows, and sheet names from an uploaded CSV or Excel file."""
    path = Path(file_path)
    sheets: List[str] = []

    if file_format in ("xlsx", "xls"):
        excel = pd.ExcelFile(path)
        sheets = excel.sheet_names
        selected_sheet = sheet_name if sheet_name in sheets else sheets[0]
        df = pd.read_excel(excel, sheet_name=selected_sheet, nrows=10, dtype=str)
        df = df.fillna("")
    else:
        selected_sheet = ""
        df = pd.read_csv(path, nrows=10, dtype=str).fillna("")

    columns = [str(c) for c in df.columns]
    lower_map = {c.lower().strip(): c for c in columns}
    guessed_origin = next(
        (lower_map[k] for k in ("origin", "from", "source", "origin_name", "start", "pickup") if k in lower_map),
        columns[0] if columns else "",
    )
    guessed_dest = next(
        (lower_map[k] for k in ("destination", "dest", "to", "target", "destination_name", "end", "drop") if k in lower_map),
        columns[1] if len(columns) > 1 else guessed_origin,
    )

    return {
        "columns": columns,
        "sheets": sheets,
        "selected_sheet": selected_sheet,
        "guessed_origin_column": guessed_origin,
        "guessed_destination_column": guessed_dest,
        "preview_rows": df.head(10).to_dict(orient="records"),
    }


def _iter_od_rows(upload: ODUpload, chunk_size: int = 10000) -> Iterator[List[Dict]]:
    """Stream rows from CSV/Excel as lists of dicts without blowing up RAM."""
    path = Path(upload.file_path)
    if upload.file_format in ("xlsx", "xls"):
        df = pd.read_excel(
            path,
            sheet_name=upload.sheet_name or 0,
            dtype=str,
            engine="openpyxl" if upload.file_format == "xlsx" else None,
        ).fillna("")
        for start in range(0, len(df), chunk_size):
            yield df.iloc[start:start + chunk_size].to_dict(orient="records")
    else:
        for chunk in pd.read_csv(path, chunksize=chunk_size, dtype=str):
            yield chunk.fillna("").to_dict(orient="records")


def _confidence_tier(score: float) -> str:
    if score >= 0.80:
        return "high"
    if score >= 0.60:
        return "medium"
    if score > 0.0:
        return "low"
    return "none"


def _combine_row_status(origin_status: str, dest_status: str) -> str:
    if origin_status == "mapped" and dest_status == "mapped":
        return "mapped"
    if origin_status == "unmatched" and dest_status == "unmatched":
        return "unmatched"
    if origin_status == "outside_boundary" or dest_status == "outside_boundary":
        return "outside_boundary"
    if origin_status == "invalid_geometry" or dest_status == "invalid_geometry":
        return "invalid_geometry"
    if origin_status == "ambiguous" or dest_status == "ambiguous":
        return "ambiguous"
    return "partial"


def process_od_upload(upload: ODUpload) -> ODUpload:
    """Execute the full deduplicated OD-to-TAZ mapping job for an ODUpload."""
    start_time = time.monotonic()
    chunk_size = getattr(settings, "OD_CHUNK_SIZE", 10000)

    try:
        upload.processing_status = "processing"
        upload.progress_percent = 5.0
        upload.current_stage = "Loading TAZ spatial index"
        upload.error_message = ""
        upload.save(update_fields=["processing_status", "progress_percent", "current_stage", "error_message"])

        # Build spatial index strictly for this dataset (dataset isolation!)
        boundaries_qs = TAZBoundary.objects.filter(dataset=upload.dataset)
        assigner = SpatialTAZAssigner.from_queryset(boundaries_qs)
        if not assigner.features:
            raise ValueError("Selected TAZ dataset has no valid polygon boundaries.")

        # Phase 1: Scan input file & collect unique normalized location descriptions
        upload.current_stage = "Extracting and deduplicating unique locations"
        upload.progress_percent = 12.0
        upload.save(update_fields=["current_stage", "progress_percent"])

        unique_map: Dict[str, str] = {}  # normalized_text -> representative raw_text
        total_rows = 0
        origin_col = upload.origin_column
        dest_col = upload.destination_column

        for chunk in _iter_od_rows(upload, chunk_size=chunk_size):
            for row in chunk:
                total_rows += 1
                raw_o = str(row.get(origin_col, "") or "").strip()
                raw_d = str(row.get(dest_col, "") or "").strip()
                if raw_o:
                    norm_o = normalize_text(raw_o)
                    if norm_o and norm_o not in unique_map:
                        unique_map[norm_o] = raw_o
                if raw_d:
                    norm_d = normalize_text(raw_d)
                    if norm_d and norm_d not in unique_map:
                        unique_map[norm_d] = raw_d

        upload.total_rows = total_rows
        upload.unique_locations = len(unique_map)
        upload.current_stage = f"Resolving {len(unique_map)} unique locations (from {total_rows} OD rows)"
        upload.progress_percent = 25.0
        upload.save(update_fields=["total_rows", "unique_locations", "current_stage", "progress_percent"])

        # Phase 2: Resolve each unique location once & run spatial assignment
        resolver = LocationResolver(
            dataset=upload.dataset,
            context_state=upload.context_state or upload.dataset.default_state,
            context_city=upload.context_city or upload.dataset.default_city,
            spatial_assigner=assigner,
            use_cache=True,
        )

        resolved_lookup: Dict[str, Tuple[Dict, AssignmentResult]] = {}
        cache_hits = 0
        resolved_count = 0
        total_unique = max(len(unique_map), 1)

        # Build lookup of TAZ boundaries by taz_id for direct multi-TAZ name matches
        boundary_by_id = {b.taz_id: b for b in boundaries_qs}

        for idx, (norm_key, raw_example) in enumerate(unique_map.items(), start=1):
            resolution, was_hit = resolver.resolve_one(raw_example)
            if was_hit:
                cache_hits += 1

            selected = resolution.get("selected_candidate")
            res_status = resolution.get("resolution_status", "unmatched")

            if selected and res_status in ("resolved", "ambiguous"):
                matched_taz_ids = (selected.get("metadata") or {}).get("matched_taz_ids") or []
                matched_objs = [boundary_by_id[tid] for tid in matched_taz_ids if tid in boundary_by_id]

                if matched_objs:
                    matched_objs.sort(key=lambda b: float(b.area_sq_km or 0.0), reverse=True)
                    total_area = sum(float(b.area_sq_km or 0.0) for b in matched_objs)
                    if total_area > 0:
                        weights = [
                            {"taz_id": b.taz_id, "taz_name": b.taz_name, "weight": round(float(b.area_sq_km or 0.0) / total_area, 4)}
                            for b in matched_objs
                        ]
                    else:
                        equal_w = round(1.0 / len(matched_objs), 4)
                        weights = [
                            {"taz_id": b.taz_id, "taz_name": b.taz_name, "weight": equal_w}
                            for b in matched_objs
                        ]
                    primary = matched_objs[0]
                    is_multi = len(matched_objs) > 1
                    assignment = AssignmentResult(
                        taz_db_id=primary.id,
                        taz_id=primary.taz_id,
                        taz_name=primary.taz_name,
                        mapping_method="taz_name_area_weighted" if is_multi else "taz_name_match",
                        status="ambiguous" if is_multi else "mapped",
                        distance_m=0.0,
                        intersecting_taz_count=len(matched_objs),
                        weighted_assignments=weights,
                        notes=(
                            f"Matched {len(matched_objs)} TAZ boundaries by name; area weights assigned."
                            if is_multi
                            else "Matched TAZ boundary by name."
                        ),
                    )
                else:
                    assignment = assigner.assign(
                        lat=selected.get("latitude"),
                        lon=selected.get("longitude"),
                        geometry_wkt=selected.get("geometry_wkt") or None,
                        entity_type=selected.get("entity_type", "unknown"),
                        road_policy=upload.road_policy,
                        locality_policy=upload.locality_policy,
                        max_nearest_distance_m=upload.max_nearest_distance_m,
                    )
                    # Preserve ambiguity if candidate ranking itself was ambiguous
                    if res_status == "ambiguous" and assignment.status == "mapped":
                        assignment.status = "ambiguous"
                        assignment.notes = (assignment.notes + " Candidate ranking flagged multiple close matches.").strip()
                resolved_count += 1
            else:
                assignment = AssignmentResult(
                    status="unmatched",
                    mapping_method="unresolved_location",
                    notes="No sufficiently confident geographical candidate found.",
                )

            resolved_lookup[norm_key] = (resolution, assignment)

            if idx % 200 == 0 or idx == total_unique:
                upload.progress_percent = 25.0 + (idx / total_unique) * 45.0
                upload.cache_hits = cache_hits
                upload.resolved_locations = resolved_count
                upload.save(update_fields=["progress_percent", "cache_hits", "resolved_locations"])

        # Phase 3: Bulk-write ODRecord and MappingResult rows back to database
        upload.current_stage = "Saving mapped OD records to database"
        upload.progress_percent = 75.0
        upload.save(update_fields=["current_stage", "progress_percent"])

        with transaction.atomic():
            ODRecord.objects.filter(upload=upload).delete()
            MappingResult.objects.filter(upload=upload).delete()

        mapped_records = 0
        ambiguous_records = 0
        unmatched_records = 0
        outside_records = 0
        method_counter: Counter = Counter()
        confidence_counter: Counter = Counter()

        row_counter = 0
        for chunk in _iter_od_rows(upload, chunk_size=min(chunk_size, 5000)):
            od_objs: List[ODRecord] = []
            pending_results: List[Tuple[int, Dict, AssignmentResult, Dict, AssignmentResult, str]] = []

            for row in chunk:
                row_counter += 1
                raw_o = str(row.get(origin_col, "") or "").strip()
                raw_d = str(row.get(dest_col, "") or "").strip()
                norm_o = normalize_text(raw_o)
                norm_d = normalize_text(raw_d)

                res_o, asg_o = resolved_lookup.get(
                    norm_o,
                    ({"selected_candidate": None, "confidence": 0.0}, AssignmentResult(status="unmatched", mapping_method="empty_value")),
                )
                res_d, asg_d = resolved_lookup.get(
                    norm_d,
                    ({"selected_candidate": None, "confidence": 0.0}, AssignmentResult(status="unmatched", mapping_method="empty_value")),
                )

                row_status = _combine_row_status(asg_o.status, asg_d.status)
                if row_status == "mapped":
                    mapped_records += 1
                elif row_status in ("ambiguous", "partial"):
                    ambiguous_records += 1
                elif row_status == "outside_boundary":
                    outside_records += 1
                else:
                    unmatched_records += 1

                method_counter[asg_o.mapping_method] += 1
                method_counter[asg_d.mapping_method] += 1
                confidence_counter[_confidence_tier(float(res_o.get("confidence", 0.0)))] += 1
                confidence_counter[_confidence_tier(float(res_d.get("confidence", 0.0)))] += 1

                od_objs.append(
                    ODRecord(
                        upload=upload,
                        row_index=row_counter,
                        original_origin=raw_o,
                        original_destination=raw_d,
                        normalized_origin=norm_o,
                        normalized_destination=norm_d,
                        origin_taz_id=asg_o.taz_db_id,
                        destination_taz_id=asg_d.taz_db_id,
                        extra_data={k: v for k, v in row.items() if k not in (origin_col, dest_col)},
                    )
                )
                pending_results.append((row_counter, res_o, asg_o, res_d, asg_d, row_status))

            created_records = ODRecord.objects.bulk_create(od_objs, batch_size=2000)
            mr_objs: List[MappingResult] = []
            for rec, (_, res_o, asg_o, res_d, asg_d, row_status) in zip(created_records, pending_results):
                sel_o = res_o.get("selected_candidate") or {}
                sel_d = res_d.get("selected_candidate") or {}
                mr_objs.append(
                    MappingResult(
                        upload=upload,
                        od_record=rec,
                        origin_taz_id=asg_o.taz_db_id,
                        destination_taz_id=asg_d.taz_db_id,
                        origin_resolved_name=str(sel_o.get("name") or ""),
                        origin_lat=sel_o.get("latitude"),
                        origin_lon=sel_o.get("longitude"),
                        origin_confidence=float(res_o.get("confidence") or 0.0),
                        origin_mapping_method=asg_o.mapping_method,
                        origin_status=asg_o.status,
                        origin_weighted_assignments=asg_o.weighted_assignments,
                        origin_notes=asg_o.notes,
                        destination_resolved_name=str(sel_d.get("name") or ""),
                        destination_lat=sel_d.get("latitude"),
                        destination_lon=sel_d.get("longitude"),
                        destination_confidence=float(res_d.get("confidence") or 0.0),
                        destination_mapping_method=asg_d.mapping_method,
                        destination_status=asg_d.status,
                        destination_weighted_assignments=asg_d.weighted_assignments,
                        destination_notes=asg_d.notes,
                        resolution_status=row_status,
                    )
                )
            MappingResult.objects.bulk_create(mr_objs, batch_size=2000)

        elapsed = round(time.monotonic() - start_time, 3)
        upload.cache_hits = cache_hits
        upload.resolved_locations = resolved_count
        upload.mapped_records = mapped_records
        upload.ambiguous_records = ambiguous_records
        upload.unmatched_records = unmatched_records
        upload.outside_records = outside_records
        upload.method_breakdown = dict(method_counter)
        upload.confidence_breakdown = dict(confidence_counter)
        upload.processing_time_seconds = elapsed
        upload.processing_status = "completed"
        upload.progress_percent = 100.0
        upload.current_stage = "Completed"
        upload.completed_at = timezone.now()
        upload.save()
        return upload

    except Exception as exc:
        logger.exception("OD upload processing failed for %s", upload.id)
        upload.processing_status = "failed"
        upload.error_message = str(exc)
        upload.current_stage = "Failed"
        upload.save(update_fields=["processing_status", "error_message", "current_stage"])
        raise
