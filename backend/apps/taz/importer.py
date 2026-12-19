"""GeoJSON validator & importer for user-uploaded TAZ boundary datasets."""
from __future__ import annotations

import json
import logging
from typing import Dict, List, Optional, Tuple

from django.conf import settings
from django.db import transaction
from pyproj import CRS, Transformer
from shapely.geometry import MultiPolygon, Polygon, shape
from shapely.ops import transform as shapely_transform

from .models import TAZBoundary, TAZDataset

logger = logging.getLogger(__name__)

_TO_METRIC = Transformer.from_crs("EPSG:4326", "EPSG:3857", always_xy=True).transform


def _is_mostly_textual(features: List[Dict], key: str, sample_size: int = 25) -> bool:
    """Return True if non-empty sample values for `key` are predominantly alphabetic text (not numeric codes)."""
    non_empty = 0
    alpha_count = 0
    for feat in features[:sample_size]:
        val = (feat.get("properties") or {}).get(key)
        if val is None:
            continue
        s = str(val).strip()
        if not s:
            continue
        non_empty += 1
        if any(ch.isalpha() for ch in s):
            alpha_count += 1
    return non_empty > 0 and (alpha_count / non_empty) >= 0.6


def detect_property_fields(features: List[Dict]) -> Tuple[List[str], Optional[str], Optional[str]]:
    """Inspect GeoJSON feature properties and guess likely TAZ ID and Name columns."""
    if not features:
        return [], None, None
    props = features[0].get("properties") or {}
    keys = list(props.keys())

    id_candidates = ["taz_id", "TAZ_ID", "tazid", "TAZID", "zone_id", "ZONE_ID", "id", "ID", "fid", "objectid"]
    name_candidates = ["taz_name", "TAZ_NAME", "tazname", "zone_name", "ZONE_NAME", "ward_name", "ward_n", "name", "NAME", "locality", "label"]
    skip_name_keys = {"description", "description2", "timestamp", "begin", "end", "altitudemode", "icon"}

    lower_map = {k.lower(): k for k in keys}
    guessed_id = next((lower_map[c.lower()] for c in id_candidates if c.lower() in lower_map), keys[0] if keys else None)

    # 1. Exact priority candidate that actually contains textual names (avoids numeric "Name": "105")
    guessed_name = next(
        (lower_map[c.lower()] for c in name_candidates if c.lower() in lower_map and _is_mostly_textual(features, lower_map[c.lower()])),
        None,
    )
    # 2. Any textual property whose key suggests a ward/zone/area/name label
    if not guessed_name:
        for k in keys:
            kl = k.lower()
            if k == guessed_id or kl in skip_name_keys:
                continue
            if any(tok in kl for tok in ("ward", "zone", "area", "local", "name", "label", "title")) and _is_mostly_textual(features, k):
                guessed_name = k
                break
    # 3. Fallback to first textual non-metadata column
    if not guessed_name:
        for k in keys:
            if k != guessed_id and k.lower() not in skip_name_keys and _is_mostly_textual(features, k):
                guessed_name = k
                break
    # 4. Legacy fallback
    if not guessed_name:
        guessed_name = next((lower_map[c.lower()] for c in name_candidates if c.lower() in lower_map), keys[1] if len(keys) > 1 else guessed_id)

    return keys, guessed_id, guessed_name


def extract_crs(geojson_data: Dict) -> str:
    """Extract CRS string from GeoJSON if declared; defaults to EPSG:4326."""
    crs_obj = geojson_data.get("crs")
    if isinstance(crs_obj, dict):
        props = crs_obj.get("properties") or {}
        name = props.get("name")
        if name:
            return str(name)
    return "EPSG:4326"


def _build_reprojector(crs_str: str):
    """Return a transform callable to EPSG:4326 if source CRS is non-WGS84."""
    try:
        src_crs = CRS.from_user_input(crs_str)
        dst_crs = CRS.from_epsg(4326)
        if src_crs.equals(dst_crs):
            return None
        transformer = Transformer.from_crs(src_crs, dst_crs, always_xy=True)
        return transformer.transform
    except Exception as exc:
        logger.warning("Could not parse CRS '%s' (%s); assuming EPSG:4326.", crs_str, exc)
        return None


def _to_2d(geom):
    """Strip Z/M coordinates so PostGIS 2D MultiPolygonField accepts KML-exported 3D GeoJSON."""
    if getattr(geom, "has_z", False):
        return shapely_transform(lambda x, y, *_: (x, y), geom)
    return geom


def _ensure_multipolygon(geom) -> Optional[MultiPolygon]:
    if geom is None or geom.is_empty:
        return None
    geom = _to_2d(geom)
    if not geom.is_valid:
        geom = geom.buffer(0)
    if geom.is_empty:
        return None
    if isinstance(geom, Polygon):
        return MultiPolygon([geom])
    if isinstance(geom, MultiPolygon):
        return geom
    return None


@transaction.atomic
def import_taz_geojson(
    dataset: TAZDataset,
    geojson_data: Dict,
    id_field: Optional[str] = None,
    name_field: Optional[str] = None,
) -> TAZDataset:
    """Validate and bulk-import a GeoJSON FeatureCollection into TAZBoundary."""
    dataset.processing_status = "validating"
    dataset.save(update_fields=["processing_status"])

    if not isinstance(geojson_data, dict) or geojson_data.get("type") != "FeatureCollection":
        dataset.processing_status = "failed"
        dataset.error_message = "Uploaded file must be a valid GeoJSON FeatureCollection."
        dataset.save(update_fields=["processing_status", "error_message"])
        raise ValueError(dataset.error_message)

    features = geojson_data.get("features") or []
    if not features:
        dataset.processing_status = "failed"
        dataset.error_message = "GeoJSON FeatureCollection contains no features."
        dataset.save(update_fields=["processing_status", "error_message"])
        raise ValueError(dataset.error_message)

    _, guessed_id, guessed_name = detect_property_fields(features)
    resolved_id_field = id_field or guessed_id or "TAZ_ID"
    resolved_name_field = name_field or guessed_name or resolved_id_field
    crs_str = extract_crs(geojson_data)
    reprojector = _build_reprojector(crs_str)

    dataset.processing_status = "importing"
    dataset.coordinate_reference_system = crs_str
    dataset.id_field = resolved_id_field
    dataset.name_field = resolved_name_field
    dataset.save(update_fields=["processing_status", "coordinate_reference_system", "id_field", "name_field"])

    # Replace any existing boundaries for this dataset cleanly
    TAZBoundary.objects.filter(dataset=dataset).delete()

    boundaries: List[TAZBoundary] = []
    valid_count = 0
    invalid_count = 0
    seen_ids = set()
    global_min_lon = global_min_lat = float("inf")
    global_max_lon = global_max_lat = float("-inf")
    sum_lat = sum_lon = 0.0

    for idx, feat in enumerate(features):
        raw_geom = feat.get("geometry")
        props = feat.get("properties") or {}
        if not raw_geom:
            invalid_count += 1
            continue

        try:
            geom = shape(raw_geom)
            if reprojector is not None:
                geom = shapely_transform(reprojector, geom)
            mp = _ensure_multipolygon(geom)
            if mp is None:
                invalid_count += 1
                continue
        except Exception as exc:
            logger.warning("Invalid geometry at feature index %d: %s", idx, exc)
            invalid_count += 1
            continue

        raw_id = props.get(resolved_id_field)
        taz_id = str(raw_id).strip() if raw_id is not None and str(raw_id).strip() else str(idx + 1)
        # Ensure uniqueness within dataset if input GeoJSON contains duplicate IDs
        if taz_id in seen_ids:
            suffix = 2
            while f"{taz_id}_{suffix}" in seen_ids:
                suffix += 1
            taz_id = f"{taz_id}_{suffix}"
        seen_ids.add(taz_id)

        taz_name = str(props.get(resolved_name_field) or f"TAZ {taz_id}").strip()
        min_lon, min_lat, max_lon, max_lat = mp.bounds
        centroid = mp.centroid
        area_sq_km = round(float(shapely_transform(_TO_METRIC, mp).area) / 1_000_000.0, 4)

        global_min_lon = min(global_min_lon, min_lon)
        global_min_lat = min(global_min_lat, min_lat)
        global_max_lon = max(global_max_lon, max_lon)
        global_max_lat = max(global_max_lat, max_lat)
        sum_lat += centroid.y
        sum_lon += centroid.x

        kwargs = dict(
            dataset=dataset,
            taz_id=taz_id,
            taz_name=taz_name,
            centroid_lat=round(centroid.y, 6),
            centroid_lon=round(centroid.x, 6),
            area_sq_km=area_sq_km,
            min_lon=min_lon,
            min_lat=min_lat,
            max_lon=max_lon,
            max_lat=max_lat,
            properties=props,
        )
        if settings.USE_POSTGIS:
            # pyrefly: ignore[missing-import]
            from django.contrib.gis.geos import GEOSGeometry

            kwargs["geometry"] = GEOSGeometry(mp.wkt, srid=4326)
        else:
            kwargs["geometry_wkt"] = mp.wkt

        boundaries.append(TAZBoundary(**kwargs))
        valid_count += 1

    if valid_count == 0:
        dataset.processing_status = "failed"
        dataset.invalid_feature_count = invalid_count
        dataset.error_message = "No valid Polygon or MultiPolygon features found in GeoJSON."
        dataset.save(update_fields=["processing_status", "invalid_feature_count", "error_message"])
        raise ValueError(dataset.error_message)

    TAZBoundary.objects.bulk_create(boundaries, batch_size=1000)

    dataset.feature_count = len(features)
    dataset.valid_feature_count = valid_count
    dataset.invalid_feature_count = invalid_count
    dataset.bounds = [round(global_min_lon, 6), round(global_min_lat, 6), round(global_max_lon, 6), round(global_max_lat, 6)]
    dataset.centroid_lat = round(sum_lat / valid_count, 6)
    dataset.centroid_lon = round(sum_lon / valid_count, 6)
    dataset.processing_status = "ready"
    dataset.error_message = ""
    dataset.save()
    return dataset


def load_geojson_from_bytes(content: bytes) -> Dict:
    return json.loads(content.decode("utf-8"))
