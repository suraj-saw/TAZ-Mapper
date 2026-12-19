"""Spatial assignment engine mapping resolved coordinates/geometries to TAZ polygons.

Supports:
- Point-in-polygon (via Shapely STRtree spatial index)
- Nearest polygon fallback with explicit distance threshold (never silently assigns faraway TAZs)
- Road LineString / MultiLineString intersection policies:
    * representative_point
    * max_length_overlap
    * length_weighted
- Broad locality Polygon / MultiPolygon overlap policies:
    * centroid
    * max_area_overlap
    * area_weighted
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from pyproj import Transformer
from shapely import wkt as shapely_wkt
from shapely.geometry import LineString, MultiLineString, MultiPolygon, Point, Polygon
from shapely.geometry.base import BaseGeometry
from shapely.ops import transform as shapely_transform
from shapely.strtree import STRtree

logger = logging.getLogger(__name__)

# WGS84 -> Web Mercator (metric approximation suitable for relative overlap/length/area comparisons)
_TO_METRIC = Transformer.from_crs("EPSG:4326", "EPSG:3857", always_xy=True).transform


@dataclass
class TAZFeature:
    """In-memory representation of a TAZBoundary for fast STRtree spatial queries."""

    db_id: Optional[int]
    taz_id: str
    taz_name: str
    geometry: BaseGeometry
    metric_geometry: BaseGeometry = field(init=False)

    def __post_init__(self):
        self.metric_geometry = shapely_transform(_TO_METRIC, self.geometry)


@dataclass
class AssignmentResult:
    """Structured result of assigning a geographical feature to a TAZ dataset."""

    taz_db_id: Optional[int] = None
    taz_id: Optional[str] = None
    taz_name: Optional[str] = None
    mapping_method: str = "unmatched"
    status: str = "unmatched"  # mapped | ambiguous | outside_boundary | invalid_geometry | unmatched
    distance_m: Optional[float] = None
    intersecting_taz_count: int = 0
    weighted_assignments: List[Dict] = field(default_factory=list)
    notes: str = ""

    def to_dict(self) -> Dict:
        return {
            "taz_db_id": self.taz_db_id,
            "taz_id": self.taz_id,
            "taz_name": self.taz_name,
            "mapping_method": self.mapping_method,
            "status": self.status,
            "distance_m": round(self.distance_m, 2) if self.distance_m is not None else None,
            "intersecting_taz_count": self.intersecting_taz_count,
            "weighted_assignments": self.weighted_assignments,
            "notes": self.notes,
        }


class SpatialTAZAssigner:
    """Spatially indexed TAZ polygon assigner scoped to a single TAZDataset."""

    def __init__(self, features: Sequence[TAZFeature]):
        self.features: List[TAZFeature] = []
        for feat in features:
            geom = feat.geometry
            if geom is None or geom.is_empty:
                continue
            if not geom.is_valid:
                geom = geom.buffer(0)
            if geom.is_empty or not isinstance(geom, (Polygon, MultiPolygon)):
                continue
            self.features.append(
                TAZFeature(db_id=feat.db_id, taz_id=str(feat.taz_id), taz_name=feat.taz_name, geometry=geom)
            )

        self._geoms = [f.geometry for f in self.features]
        self._metric_geoms = [f.metric_geometry for f in self.features]
        self._tree = STRtree(self._geoms) if self._geoms else None
        self._metric_tree = STRtree(self._metric_geoms) if self._metric_geoms else None

    @classmethod
    def from_queryset(cls, boundaries_qs) -> "SpatialTAZAssigner":
        """Build an indexed assigner from a Django TAZBoundary queryset."""
        features: List[TAZFeature] = []
        for b in boundaries_qs:
            wkt_str = b.get_wkt()
            if not wkt_str:
                continue
            try:
                geom = shapely_wkt.loads(wkt_str)
                features.append(TAZFeature(db_id=b.id, taz_id=str(b.taz_id), taz_name=b.taz_name, geometry=geom))
            except Exception as exc:
                logger.warning("Skipping invalid TAZ boundary %s: %s", b.taz_id, exc)
        return cls(features)

    def _query_candidates(self, geom: BaseGeometry) -> List[int]:
        if not self._tree:
            return []
        idxs = self._tree.query(geom)
        return [int(i) for i in idxs]

    def is_compatible(self, lat: float, lon: float, tolerance_deg: float = 0.01) -> bool:
        """Fast check whether a coordinate lies inside or near any TAZ polygon."""
        if not self._tree:
            return False
        pt = Point(lon, lat)
        return len(self._query_candidates(pt.buffer(tolerance_deg))) > 0

    def assign(
        self,
        lat: float,
        lon: float,
        geometry_wkt: Optional[str] = None,
        entity_type: str = "unknown",
        road_policy: str = "max_length_overlap",
        locality_policy: str = "max_area_overlap",
        max_nearest_distance_m: float = 1500.0,
    ) -> AssignmentResult:
        """Assign a resolved location (point or WKT line/polygon) to the TAZ dataset."""
        if not self.features or not self._tree:
            return AssignmentResult(status="invalid_geometry", mapping_method="no_taz_loaded", notes="TAZ dataset has no valid polygons.")

        geom: Optional[BaseGeometry] = None
        if geometry_wkt:
            try:
                parsed = shapely_wkt.loads(geometry_wkt)
                if not parsed.is_empty:
                    geom = parsed if parsed.is_valid else parsed.buffer(0)
            except Exception as exc:
                logger.warning("Invalid candidate geometry WKT: %s", exc)
                return AssignmentResult(status="invalid_geometry", mapping_method="invalid_candidate_wkt", notes=str(exc))

        if geom is not None and isinstance(geom, (LineString, MultiLineString)):
            return self._assign_line(geom, road_policy=road_policy, max_nearest_distance_m=max_nearest_distance_m)

        if geom is not None and isinstance(geom, (Polygon, MultiPolygon)):
            return self._assign_polygon(geom, locality_policy=locality_policy, max_nearest_distance_m=max_nearest_distance_m)

        # Default: point assignment
        if lat is None or lon is None:
            return AssignmentResult(status="unmatched", mapping_method="missing_coordinates", notes="Candidate lacks coordinates.")
        return self._assign_point(Point(lon, lat), max_nearest_distance_m=max_nearest_distance_m)

    def _assign_point(self, pt: Point, max_nearest_distance_m: float) -> AssignmentResult:
        # 1. Exact point-in-polygon (covers includes boundary edges)
        candidate_indices = self._query_candidates(pt)
        containing: List[TAZFeature] = [
            self.features[idx] for idx in candidate_indices if self.features[idx].geometry.covers(pt)
        ]

        if len(containing) == 1:
            feat = containing[0]
            return AssignmentResult(
                taz_db_id=feat.db_id,
                taz_id=feat.taz_id,
                taz_name=feat.taz_name,
                mapping_method="point_in_polygon",
                status="mapped",
                distance_m=0.0,
                intersecting_taz_count=1,
                weighted_assignments=[{"taz_id": feat.taz_id, "taz_name": feat.taz_name, "weight": 1.0}],
            )

        if len(containing) > 1:
            feat = containing[0]
            return AssignmentResult(
                taz_db_id=feat.db_id,
                taz_id=feat.taz_id,
                taz_name=feat.taz_name,
                mapping_method="point_on_shared_boundary",
                status="ambiguous",
                distance_m=0.0,
                intersecting_taz_count=len(containing),
                weighted_assignments=[
                    {"taz_id": f.taz_id, "taz_name": f.taz_name, "weight": round(1.0 / len(containing), 4)}
                    for f in containing
                ],
                notes=f"Point lies on shared boundary of {len(containing)} TAZ polygons.",
            )

        # 2. Nearest TAZ polygon fallback with explicit distance threshold
        pt_m = shapely_transform(_TO_METRIC, pt)
        nearest_idx = int(self._metric_tree.nearest(pt_m))
        nearest_feat = self.features[nearest_idx]
        dist_m = float(nearest_feat.metric_geometry.distance(pt_m))

        if dist_m <= max_nearest_distance_m:
            return AssignmentResult(
                taz_db_id=nearest_feat.db_id,
                taz_id=nearest_feat.taz_id,
                taz_name=nearest_feat.taz_name,
                mapping_method="nearest_polygon",
                status="ambiguous",
                distance_m=dist_m,
                intersecting_taz_count=0,
                weighted_assignments=[{"taz_id": nearest_feat.taz_id, "taz_name": nearest_feat.taz_name, "weight": 1.0}],
                notes=f"Point is {dist_m:.1f} m outside nearest TAZ boundary (within {max_nearest_distance_m:.0f} m threshold).",
            )

        return AssignmentResult(
            taz_db_id=None,
            taz_id=None,
            taz_name=None,
            mapping_method="outside_boundary",
            status="outside_boundary",
            distance_m=dist_m,
            intersecting_taz_count=0,
            weighted_assignments=[],
            notes=f"Point is {dist_m:.1f} m outside TAZ dataset extent (exceeds {max_nearest_distance_m:.0f} m threshold).",
        )

    def _assign_line(self, line: BaseGeometry, road_policy: str, max_nearest_distance_m: float) -> AssignmentResult:
        if road_policy == "representative_point":
            rep_pt = line.representative_point()
            res = self._assign_point(rep_pt, max_nearest_distance_m=max_nearest_distance_m)
            if res.status in ("mapped", "ambiguous"):
                res.mapping_method = "road_representative_point"
                res.notes = (res.notes + " Assigned using road representative point.").strip()
            return res

        line_m = shapely_transform(_TO_METRIC, line)
        idxs = self._query_candidates(line)
        overlaps: List[Tuple[TAZFeature, float]] = []
        for idx in idxs:
            feat = self.features[idx]
            inter = feat.metric_geometry.intersection(line_m)
            length_m = float(inter.length)
            if length_m > 0.0:
                overlaps.append((feat, length_m))

        if not overlaps:
            return self._assign_point(line.representative_point(), max_nearest_distance_m=max_nearest_distance_m)

        overlaps.sort(key=lambda x: x[1], reverse=True)
        total_len = sum(l for _, l in overlaps)
        weights = [
            {"taz_id": feat.taz_id, "taz_name": feat.taz_name, "weight": round(length / total_len, 4)}
            for feat, length in overlaps
        ]
        top_feat, top_len = overlaps[0]
        is_multi = len(overlaps) > 1

        if road_policy == "length_weighted":
            return AssignmentResult(
                taz_db_id=top_feat.db_id,
                taz_id=top_feat.taz_id,
                taz_name=top_feat.taz_name,
                mapping_method="road_length_weighted",
                status="ambiguous" if is_multi else "mapped",
                distance_m=0.0,
                intersecting_taz_count=len(overlaps),
                weighted_assignments=weights,
                notes=f"Road intersects {len(overlaps)} TAZ polygons; weights distributed by segment length." if is_multi else "Road lies entirely within one TAZ.",
            )

        # Default: max_length_overlap
        return AssignmentResult(
            taz_db_id=top_feat.db_id,
            taz_id=top_feat.taz_id,
            taz_name=top_feat.taz_name,
            mapping_method="road_max_length_overlap",
            status="ambiguous" if is_multi else "mapped",
            distance_m=0.0,
            intersecting_taz_count=len(overlaps),
            weighted_assignments=weights,
            notes=f"Road intersects {len(overlaps)} TAZ polygons; assigned to maximum length overlap ({top_len/total_len*100:.1f}%)." if is_multi else "Road lies entirely within one TAZ.",
        )

    def _assign_polygon(self, poly: BaseGeometry, locality_policy: str, max_nearest_distance_m: float) -> AssignmentResult:
        if locality_policy == "centroid":
            centroid_pt = poly.centroid
            res = self._assign_point(centroid_pt, max_nearest_distance_m=max_nearest_distance_m)
            if res.status in ("mapped", "ambiguous"):
                res.mapping_method = "locality_centroid"
                res.notes = (res.notes + " Assigned using locality polygon centroid.").strip()
            return res

        poly_m = shapely_transform(_TO_METRIC, poly)
        idxs = self._query_candidates(poly)
        overlaps: List[Tuple[TAZFeature, float]] = []
        for idx in idxs:
            feat = self.features[idx]
            inter = feat.metric_geometry.intersection(poly_m)
            area_m2 = float(inter.area)
            if area_m2 > 0.0:
                overlaps.append((feat, area_m2))

        if not overlaps:
            return self._assign_point(poly.centroid, max_nearest_distance_m=max_nearest_distance_m)

        overlaps.sort(key=lambda x: x[1], reverse=True)
        total_area = sum(a for _, a in overlaps)
        weights = [
            {"taz_id": feat.taz_id, "taz_name": feat.taz_name, "weight": round(area / total_area, 4)}
            for feat, area in overlaps
        ]
        top_feat, top_area = overlaps[0]
        is_multi = len(overlaps) > 1

        if locality_policy == "area_weighted":
            return AssignmentResult(
                taz_db_id=top_feat.db_id,
                taz_id=top_feat.taz_id,
                taz_name=top_feat.taz_name,
                mapping_method="locality_area_weighted",
                status="ambiguous" if is_multi else "mapped",
                distance_m=0.0,
                intersecting_taz_count=len(overlaps),
                weighted_assignments=weights,
                notes=f"Locality overlaps {len(overlaps)} TAZ polygons; weights distributed by area overlap." if is_multi else "Locality lies entirely within one TAZ.",
            )

        # Default: max_area_overlap
        return AssignmentResult(
            taz_db_id=top_feat.db_id,
            taz_id=top_feat.taz_id,
            taz_name=top_feat.taz_name,
            mapping_method="locality_max_area_overlap",
            status="ambiguous" if is_multi else "mapped",
            distance_m=0.0,
            intersecting_taz_count=len(overlaps),
            weighted_assignments=weights,
            notes=f"Locality overlaps {len(overlaps)} TAZ polygons; assigned to maximum area overlap ({top_area/total_area*100:.1f}%)." if is_multi else "Locality lies entirely within one TAZ.",
        )
