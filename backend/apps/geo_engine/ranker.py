"""Hybrid multi-factor geographical candidate ranking engine.

Ranks candidate places from Pelias, OSM/GeoNames/PIN gazetteer using:
1. Name similarity (exact, normalized, alias, RapidFuzz WRatio + token_sort_ratio + phonetic boost)
2. City & state administrative consistency
3. Place category / entity type consistency
4. Geographic relevance to the uploaded TAZ dataset centroid / bbox
5. Spatial compatibility with uploaded TAZ boundaries
6. Source reliability weight
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

try:
    from rapidfuzz import fuzz  # type: ignore
except ImportError:
    from difflib import SequenceMatcher

    class _FallbackFuzz:
        @staticmethod
        def WRatio(a: str, b: str) -> float:
            return SequenceMatcher(None, a, b).ratio() * 100.0

        @staticmethod
        def token_sort_ratio(a: str, b: str) -> float:
            return SequenceMatcher(None, " ".join(sorted(a.split())), " ".join(sorted(b.split()))).ratio() * 100.0

    fuzz = _FallbackFuzz()  # type: ignore

from .nlp_extractor import ExtractedLocation
from .normalizer import normalize_for_matching, phonetic_key_india


SOURCE_RELIABILITY: Dict[str, float] = {
    "pelias": 0.95,
    "osm": 0.92,
    "geonames": 0.85,
    "india_pincode": 0.80,
    "manual": 0.98,
    "taz_secondary": 0.55,
}

# Compatible entity type groupings
ENTITY_COMPATIBILITY: Dict[str, set[str]] = {
    "road": {"road", "street", "highway"},
    "railway_station": {"railway_station", "station", "transit", "landmark"},
    "airport": {"airport", "landmark"},
    "bus_stand": {"bus_stand", "station", "transit", "landmark"},
    "mall": {"mall", "landmark", "poi", "venue"},
    "hospital": {"hospital", "landmark", "poi", "venue"},
    "landmark": {"landmark", "poi", "venue", "mall", "hospital", "railway_station", "airport", "bus_stand"},
    "locality": {"locality", "neighbourhood", "suburb", "village", "town", "city", "pincode"},
    "city": {"city", "town", "district", "locality"},
    "pincode": {"pincode", "locality"},
}


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in kilometers between two WGS84 points."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlambda = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2.0) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlambda / 2.0) ** 2
    return r * 2.0 * math.atan2(math.sqrt(a), math.sqrt(1.0 - a))


@dataclass
class GeoCandidate:
    """Normalized candidate geographical entity returned by any search source."""

    name: str
    latitude: float
    longitude: float
    source: str
    source_identifier: str = ""
    entity_type: str = "unknown"
    city: str = ""
    district: str = ""
    state: str = ""
    pincode: str = ""
    aliases: List[str] = field(default_factory=list)
    geometry_wkt: str = ""
    geocoder_confidence: float = 0.0
    license: str = ""
    metadata: Dict = field(default_factory=dict)

    # Populated during ranking
    score: float = 0.0
    score_breakdown: Dict[str, float] = field(default_factory=dict)
    spatially_compatible: bool = False

    def to_dict(self) -> Dict:
        return {
            "name": self.name,
            "latitude": round(self.latitude, 6),
            "longitude": round(self.longitude, 6),
            "source": self.source,
            "source_identifier": self.source_identifier,
            "entity_type": self.entity_type,
            "city": self.city,
            "district": self.district,
            "state": self.state,
            "pincode": self.pincode,
            "aliases": self.aliases[:5],
            "geometry_wkt": self.geometry_wkt,
            "geocoder_confidence": round(self.geocoder_confidence, 4),
            "license": self.license,
            "score": round(self.score, 4),
            "score_breakdown": {k: round(v, 4) for k, v in self.score_breakdown.items()},
            "spatially_compatible": self.spatially_compatible,
            "metadata": self.metadata,
        }


class HybridCandidateRanker:
    """Ranks geographical candidates using weighted multi-factor scoring."""

    WEIGHTS = {
        "name_similarity": 0.34,
        "context_consistency": 0.20,
        "entity_type": 0.12,
        "geo_relevance": 0.16,
        "spatial_compatibility": 0.12,
        "source_reliability": 0.06,
    }

    def __init__(self, ambiguity_margin: float = 0.07):
        self.ambiguity_margin = ambiguity_margin

    def _name_score(self, query_name: str, candidate: GeoCandidate) -> float:
        q_norm = normalize_for_matching(query_name)
        if not q_norm:
            return 0.0

        names_to_compare = [candidate.name] + list(candidate.aliases or [])
        q_phonetic = phonetic_key_india(q_norm)
        best = 0.0

        for cand_name in names_to_compare:
            c_norm = normalize_for_matching(cand_name)
            if not c_norm:
                continue
            if q_norm == c_norm:
                return 1.0
            wratio = fuzz.WRatio(q_norm, c_norm) / 100.0
            token_sort = fuzz.token_sort_ratio(q_norm, c_norm) / 100.0
            text_score = max(wratio, token_sort)

            # Phonetic boost for Indian transliteration variants (e.g., Damas Road vs Dumas Road)
            c_phonetic = phonetic_key_india(c_norm)
            if q_phonetic and c_phonetic:
                if q_phonetic == c_phonetic:
                    text_score = max(text_score, 0.93)
                else:
                    ph_sim = fuzz.token_sort_ratio(q_phonetic, c_phonetic) / 100.0
                    if ph_sim >= 0.85:
                        text_score = max(text_score, 0.82 * ph_sim + 0.15 * text_score)

            if text_score > best:
                best = text_score
        return min(1.0, best)

    def _context_score(self, extracted: ExtractedLocation, candidate: GeoCandidate) -> float:
        checks: List[float] = []

        if extracted.city and candidate.city:
            q_city = normalize_for_matching(extracted.city)
            c_city = normalize_for_matching(candidate.city)
            sim = fuzz.WRatio(q_city, c_city) / 100.0
            checks.append(1.0 if sim >= 0.9 else (0.5 if sim >= 0.7 else 0.0))
        elif extracted.city:
            checks.append(0.35)

        if extracted.state and candidate.state:
            q_state = normalize_for_matching(extracted.state)
            c_state = normalize_for_matching(candidate.state)
            sim = fuzz.WRatio(q_state, c_state) / 100.0
            checks.append(1.0 if sim >= 0.9 else (0.5 if sim >= 0.7 else 0.0))
        elif extracted.state:
            checks.append(0.35)

        if extracted.pincode and candidate.pincode:
            checks.append(1.0 if extracted.pincode == candidate.pincode else 0.1)

        if not checks:
            return 0.5  # Neutral when no context provided on either side
        return sum(checks) / len(checks)

    def _entity_type_score(self, extracted: ExtractedLocation, candidate: GeoCandidate) -> float:
        q_type = (extracted.entity_type or "unknown").lower()
        c_type = (candidate.entity_type or "unknown").lower()
        if q_type == "unknown" or c_type == "unknown":
            return 0.5
        if q_type == c_type:
            return 1.0
        compatible = ENTITY_COMPATIBILITY.get(q_type, set())
        if c_type in compatible:
            return 0.8
        # Strongly separate locality queries from road/street matches so "Udhna" doesn't resolve to "Udhna Road"
        if q_type == "locality" and c_type in ("road", "street", "highway"):
            return 0.05
        return 0.25

    def _geo_relevance_score(
        self,
        candidate: GeoCandidate,
        dataset_centroid: Optional[Tuple[float, float]] = None,
        dataset_bounds: Optional[List[float]] = None,
    ) -> float:
        if dataset_bounds and len(dataset_bounds) == 4:
            min_lon, min_lat, max_lon, max_lat = dataset_bounds
            if min_lon <= candidate.longitude <= max_lon and min_lat <= candidate.latitude <= max_lat:
                return 1.0
            # Expand tolerance slightly (approx 5-10km outside bbox)
            lon_pad = max((max_lon - min_lon) * 0.25, 0.05)
            lat_pad = max((max_lat - min_lat) * 0.25, 0.05)
            if (min_lon - lon_pad) <= candidate.longitude <= (max_lon + lon_pad) and (min_lat - lat_pad) <= candidate.latitude <= (max_lat + lat_pad):
                return 0.7

        if dataset_centroid:
            dist_km = haversine_km(dataset_centroid[0], dataset_centroid[1], candidate.latitude, candidate.longitude)
            if dist_km <= 10:
                return 0.95
            if dist_km <= 25:
                return 0.75
            if dist_km <= 60:
                return 0.5
            if dist_km <= 150:
                return 0.25
            return 0.05

        return 0.5

    def rank(
        self,
        extracted: ExtractedLocation,
        candidates: List[GeoCandidate],
        dataset_centroid: Optional[Tuple[float, float]] = None,
        dataset_bounds: Optional[List[float]] = None,
        spatial_check_fn=None,
    ) -> Tuple[List[GeoCandidate], str, float]:
        """Score and sort candidates, returning (ranked_candidates, resolution_status, confidence)."""
        if not candidates:
            return [], "unmatched", 0.0

        query_name = extracted.place_name or extracted.cleaned_query or extracted.normalized_text

        for cand in candidates:
            name_s = self._name_score(query_name, cand)
            ctx_s = self._context_score(extracted, cand)
            type_s = self._entity_type_score(extracted, cand)
            geo_s = self._geo_relevance_score(cand, dataset_centroid, dataset_bounds)

            compat_s = 0.5
            if spatial_check_fn is not None:
                is_compat = bool(spatial_check_fn(cand))
                cand.spatially_compatible = is_compat
                compat_s = 1.0 if is_compat else 0.15
            else:
                compat_s = geo_s

            src_s = SOURCE_RELIABILITY.get(cand.source, 0.5)
            if cand.geocoder_confidence > 0:
                src_s = 0.5 * src_s + 0.5 * min(1.0, cand.geocoder_confidence)

            breakdown = {
                "name_similarity": name_s,
                "context_consistency": ctx_s,
                "entity_type": type_s,
                "geo_relevance": geo_s,
                "spatial_compatibility": compat_s,
                "source_reliability": src_s,
            }
            cand.score_breakdown = breakdown
            cand.score = sum(self.WEIGHTS[k] * breakdown[k] for k in self.WEIGHTS)

        ranked = sorted(candidates, key=lambda c: c.score, reverse=True)
        top = ranked[0]

        # Guard against poor textual matches claiming false certainty
        if top.score < 0.42 or top.score_breakdown.get("name_similarity", 0.0) < 0.45:
            return ranked, "unmatched", round(top.score, 4)

        # Detect ambiguity when top two distinct locations are very close in score
        if len(ranked) >= 2:
            second = ranked[1]
            dist_km = haversine_km(top.latitude, top.longitude, second.latitude, second.longitude)
            if dist_km > 0.75 and (top.score - second.score) < self.ambiguity_margin:
                return ranked, "ambiguous", round(top.score, 4)

        return ranked, "resolved", round(top.score, 4)
