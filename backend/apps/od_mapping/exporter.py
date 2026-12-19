"""Export enriched Excel (.xlsx) and CSV files preserving every original row and column."""
from __future__ import annotations

import io
from pathlib import Path
from typing import List

import pandas as pd

from apps.taz.models import TAZBoundary

from .models import MappingResult, ODUpload

APPENDED_COLUMNS: List[str] = [
    "Origin_TAZ_ID",
    "Origin_TAZ_Name",
    "Origin_All_TAZs",
    "Origin_Latitude",
    "Origin_Longitude",
    "Origin_Confidence",
    "Origin_Mapping_Method",
    "Destination_TAZ_ID",
    "Destination_TAZ_Name",
    "Destination_All_TAZs",
    "Destination_Latitude",
    "Destination_Longitude",
    "Destination_Confidence",
    "Destination_Mapping_Method",
    "Mapping_Status",
]


def _export_taz_code(taz: TAZBoundary) -> str:
    """Prefer the numerical 'Name' property from GeoJSON properties when present; else fall back to taz_id."""
    props = taz.properties or {}
    for key in ("Name", "name", "NAME"):
        val = props.get(key)
        if val is not None:
            s = str(val).strip()
            if s and s.isdigit():
                return s
    return taz.taz_id


def _build_taz_code_map(upload: ODUpload) -> dict[str, str]:
    """Map internal taz_id -> exported numerical zone code for the upload's TAZ dataset."""
    return {
        b.taz_id: _export_taz_code(b)
        for b in TAZBoundary.objects.filter(dataset=upload.dataset).only("taz_id", "properties")
    }


def _format_all_tazs(weighted: list, code_map: dict[str, str] | None = None) -> str:
    if not weighted:
        return ""
    cmap = code_map or {}
    if len(weighted) == 1:
        tid = str(weighted[0].get("taz_id", ""))
        return cmap.get(tid, tid)
    return ", ".join(
        f"{cmap.get(str(w.get('taz_id', '')), str(w.get('taz_id', '')))} ({round(float(w.get('weight', 0.0)) * 100, 1)}%)"
        for w in weighted
    )


def build_enriched_dataframe(upload: ODUpload) -> pd.DataFrame:
    """Merge MappingResult columns back onto the original uploaded OD table in exact row order."""
    path = Path(upload.file_path)
    if upload.file_format in ("xlsx", "xls"):
        df = pd.read_excel(path, sheet_name=upload.sheet_name or 0, dtype=str).fillna("")
    else:
        df = pd.read_csv(path, dtype=str).fillna("")

    results = (
        MappingResult.objects.filter(upload=upload)
        .select_related("od_record", "origin_taz", "destination_taz")
        .order_by("od_record__row_index")
    )

    code_map = _build_taz_code_map(upload)

    extra_rows = {col: [] for col in APPENDED_COLUMNS}
    for mr in results:
        extra_rows["Origin_TAZ_ID"].append(code_map.get(mr.origin_taz.taz_id, mr.origin_taz.taz_id) if mr.origin_taz else "")
        extra_rows["Origin_TAZ_Name"].append(mr.origin_taz.taz_name if mr.origin_taz else "NA")
        extra_rows["Origin_All_TAZs"].append(_format_all_tazs(mr.origin_weighted_assignments or [], code_map))
        extra_rows["Origin_Latitude"].append(mr.origin_lat if mr.origin_lat is not None else "")
        extra_rows["Origin_Longitude"].append(mr.origin_lon if mr.origin_lon is not None else "")
        extra_rows["Origin_Confidence"].append(round(mr.origin_confidence, 4))
        extra_rows["Origin_Mapping_Method"].append(mr.origin_mapping_method)
        extra_rows["Destination_TAZ_ID"].append(code_map.get(mr.destination_taz.taz_id, mr.destination_taz.taz_id) if mr.destination_taz else "")
        extra_rows["Destination_TAZ_Name"].append(mr.destination_taz.taz_name if mr.destination_taz else "NA")
        extra_rows["Destination_All_TAZs"].append(_format_all_tazs(mr.destination_weighted_assignments or [], code_map))
        extra_rows["Destination_Latitude"].append(mr.destination_lat if mr.destination_lat is not None else "")
        extra_rows["Destination_Longitude"].append(mr.destination_lon if mr.destination_lon is not None else "")
        extra_rows["Destination_Confidence"].append(round(mr.destination_confidence, 4))
        extra_rows["Destination_Mapping_Method"].append(mr.destination_mapping_method)
        extra_rows["Mapping_Status"].append(mr.resolution_status)

    # Pad gracefully if row counts differ for any reason
    n = len(df)
    for col in APPENDED_COLUMNS:
        vals = extra_rows[col]
        if len(vals) < n:
            vals.extend([""] * (n - len(vals)))
        df[col] = vals[:n]
    return df


def build_weighted_dataframe(upload: ODUpload) -> pd.DataFrame:
    """Build multi-TAZ weighted distribution table for traffic-demand analysis."""
    results = (
        MappingResult.objects.filter(upload=upload)
        .select_related("od_record")
        .order_by("od_record__row_index")
    )
    code_map = _build_taz_code_map(upload)
    rows = []
    for mr in results:
        for side, raw_name, weights, method, status in (
            ("origin", mr.od_record.original_origin, mr.origin_weighted_assignments or [], mr.origin_mapping_method, mr.origin_status),
            ("destination", mr.od_record.original_destination, mr.destination_weighted_assignments or [], mr.destination_mapping_method, mr.destination_status),
        ):
            if not weights:
                rows.append({
                    "Row_Index": mr.od_record.row_index,
                    "Role": side,
                    "Original_Location": raw_name,
                    "TAZ_ID": "",
                    "TAZ_Name": "NA",
                    "Weight": 0.0,
                    "Mapping_Method": method,
                    "Status": status,
                })
            else:
                for w in weights:
                    raw_tid = str(w.get("taz_id", ""))
                    rows.append({
                        "Row_Index": mr.od_record.row_index,
                        "Role": side,
                        "Original_Location": raw_name,
                        "TAZ_ID": code_map.get(raw_tid, raw_tid),
                        "TAZ_Name": w.get("taz_name", ""),
                        "Weight": w.get("weight", 1.0),
                        "Mapping_Method": method,
                        "Status": status,
                    })
    return pd.DataFrame(rows)


def export_excel_bytes(upload: ODUpload, include_weighted_sheet: bool = True) -> bytes:
    """Generate enriched .xlsx workbook in memory."""
    df = build_enriched_dataframe(upload)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        df.to_excel(writer, index=False, sheet_name="Mapped_OD")
        if include_weighted_sheet:
            wdf = build_weighted_dataframe(upload)
            if not wdf.empty:
                wdf.to_excel(writer, index=False, sheet_name="Weighted_TAZ_Assignments")
    buf.seek(0)
    return buf.getvalue()


def export_csv_bytes(upload: ODUpload) -> bytes:
    df = build_enriched_dataframe(upload)
    return df.to_csv(index=False).encode("utf-8-sig")


def export_weighted_csv_bytes(upload: ODUpload) -> bytes:
    df = build_weighted_dataframe(upload)
    return df.to_csv(index=False).encode("utf-8-sig")
