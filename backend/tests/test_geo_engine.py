"""Unit tests for the Geographical Intelligence Engine:
- Name normalization & Indian abbreviation/phonetic handling
- NLP spatial relation & entity extraction
- Hybrid candidate ranking & ambiguity detection
- Spatial TAZ assignment: point-in-polygon, nearest threshold, road & locality policies
"""
import pytest
from shapely.geometry import LineString, Polygon

from apps.geo_engine.nlp_extractor import LocationNLPExtractor
from apps.geo_engine.normalizer import (
    build_context_hash,
    detect_state,
    extract_pincode,
    normalize_text,
    phonetic_key_india,
)
from apps.geo_engine.ranker import GeoCandidate, HybridCandidateRanker
from apps.geo_engine.spatial_assigner import SpatialTAZAssigner, TAZFeature


class TestNormalization:
    def test_abbreviation_expansion_and_cleanup(self):
        assert normalize_text("Nr. Dumas Rd., Surat") == "near dumas road, surat"
        assert normalize_text("Opp. VR Mall, Surat") == "opposite vr mall, surat"
        assert normalize_text("B/H City Hosp., Ahmedabad") == "behind city hospital, ahmedabad"
        assert normalize_text("Surat Rly. Stn.") == "surat railway station"

    def test_extract_pincode(self):
        assert extract_pincode("Adajan, Surat 395009, Gujarat") == "395009"
        assert extract_pincode("No pin here 12345") is None

    def test_detect_state_variants(self):
        assert detect_state("Surat, Gujrat") == "Gujarat"
        assert detect_state("Pune, Maharashtra") == "Maharashtra"
        assert detect_state("New Delhi") == "Delhi"

    def test_phonetic_similarity_indian_variants(self):
        # Damas Road vs Dumas Road share the same consonant skeleton
        assert phonetic_key_india("Damas Road") == phonetic_key_india("Dumas Road")

    def test_context_hash_isolation(self):
        h1 = build_context_hash(dataset_id="ds-1", state="Gujarat", city="Surat")
        h2 = build_context_hash(dataset_id="ds-2", state="Gujarat", city="Surat")
        assert h1 != h2


class TestNLPExtractor:
    def setup_method(self):
        self.extractor = LocationNLPExtractor()

    def test_extract_near_road_with_city_state(self):
        res = self.extractor.extract("Near Dumas Road, Surat, Gujarat")
        assert res.relation == "near"
        assert res.place_name.lower() == "dumas road"
        assert res.entity_type == "road"
        assert res.city == "Surat"
        assert res.state == "Gujarat"

    def test_extract_opposite_mall(self):
        res = self.extractor.extract("Opposite VR Mall, Surat")
        assert res.relation == "opposite"
        assert res.entity_type == "mall"
        assert res.city == "Surat"

    def test_extract_railway_station(self):
        res = self.extractor.extract("Surat Rly. Stn.")
        assert res.entity_type == "railway_station"
        assert "station" in res.place_name.lower()


class TestCandidateRanker:
    def setup_method(self):
        self.extractor = LocationNLPExtractor()
        self.ranker = HybridCandidateRanker(ambiguity_margin=0.07)

    def test_context_and_geo_relevance_beat_wrong_city_exact_name(self):
        extracted = self.extractor.extract("Station Road, Surat, Gujarat")
        wrong_city = GeoCandidate(
            name="Station Road",
            latitude=26.9124,
            longitude=75.7873,
            source="osm",
            entity_type="road",
            city="Jaipur",
            state="Rajasthan",
        )
        right_city = GeoCandidate(
            name="Station Road",
            latitude=21.2049,
            longitude=72.8407,
            source="osm",
            entity_type="road",
            city="Surat",
            state="Gujarat",
        )
        ranked, status, confidence = self.ranker.rank(
            extracted=extracted,
            candidates=[wrong_city, right_city],
            dataset_centroid=(21.1702, 72.8311),
            dataset_bounds=[72.72, 21.10, 72.92, 21.28],
            spatial_check_fn=lambda c: c.city == "Surat",
        )
        assert status == "resolved"
        assert ranked[0].city == "Surat"
        assert confidence > ranked[1].score

    def test_ambiguity_detection_for_close_distinct_candidates(self):
        extracted = self.extractor.extract("Main Road, TestCity")
        c1 = GeoCandidate(name="Main Road", latitude=21.15, longitude=72.80, source="osm", entity_type="road", city="TestCity")
        c2 = GeoCandidate(name="Main Road", latitude=21.20, longitude=72.85, source="osm", entity_type="road", city="TestCity")
        _, status, _ = self.ranker.rank(
            extracted=extracted,
            candidates=[c1, c2],
            dataset_centroid=(21.175, 72.825),
            dataset_bounds=[72.70, 21.10, 72.90, 21.25],
        )
        assert status == "ambiguous"


class TestSpatialTAZAssigner:
    def setup_method(self):
        # Two synthetic adjacent rectangular TAZ polygons (generic, non-hardcoded)
        self.taz_a = TAZFeature(
            db_id=1,
            taz_id="Z1",
            taz_name="Zone West",
            geometry=Polygon([(72.80, 21.10), (72.85, 21.10), (72.85, 21.20), (72.80, 21.20), (72.80, 21.10)]),
        )
        self.taz_b = TAZFeature(
            db_id=2,
            taz_id="Z2",
            taz_name="Zone East",
            geometry=Polygon([(72.85, 21.10), (72.90, 21.10), (72.90, 21.20), (72.85, 21.20), (72.85, 21.10)]),
        )
        self.assigner = SpatialTAZAssigner([self.taz_a, self.taz_b])

    def test_point_in_polygon(self):
        res = self.assigner.assign(lat=21.15, lon=72.82)
        assert res.status == "mapped"
        assert res.taz_id == "Z1"
        assert res.mapping_method == "point_in_polygon"

    def test_outside_boundary_respects_threshold(self):
        # Very far point must be marked outside_boundary (never silently assigned)
        res = self.assigner.assign(lat=22.50, lon=73.50, max_nearest_distance_m=1000.0)
        assert res.status == "outside_boundary"
        assert res.taz_id is None

    def test_road_intersection_max_length_and_weighted(self):
        # Road runs from 72.83 -> 72.89 (2/6 in Z1, 4/6 in Z2)
        road = LineString([(72.83, 21.15), (72.89, 21.15)])
        res_max = self.assigner.assign(lat=21.15, lon=72.86, geometry_wkt=road.wkt, entity_type="road", road_policy="max_length_overlap")
        assert res_max.taz_id == "Z2"
        assert res_max.status == "ambiguous"
        assert res_max.intersecting_taz_count == 2
        assert len(res_max.weighted_assignments) == 2

        res_wt = self.assigner.assign(lat=21.15, lon=72.86, geometry_wkt=road.wkt, entity_type="road", road_policy="length_weighted")
        assert res_wt.mapping_method == "road_length_weighted"
        total_weight = sum(w["weight"] for w in res_wt.weighted_assignments)
        assert pytest.approx(total_weight, rel=1e-2) == 1.0

    def test_road_representative_point(self):
        road = LineString([(72.81, 21.15), (72.84, 21.15)])
        res = self.assigner.assign(lat=21.15, lon=72.82, geometry_wkt=road.wkt, entity_type="road", road_policy="representative_point")
        assert res.taz_id == "Z1"
        assert res.mapping_method == "road_representative_point"

    def test_locality_polygon_overlap_policies(self):
        # Locality covers 0.01 deg in Z1 and 0.03 deg in Z2
        loc_poly = Polygon([(72.84, 21.12), (72.88, 21.12), (72.88, 21.18), (72.84, 21.18), (72.84, 21.12)])
        res_max = self.assigner.assign(lat=21.15, lon=72.86, geometry_wkt=loc_poly.wkt, entity_type="locality", locality_policy="max_area_overlap")
        assert res_max.taz_id == "Z2"
        assert res_max.mapping_method == "locality_max_area_overlap"
        assert res_max.intersecting_taz_count == 2

        res_cent = self.assigner.assign(lat=21.15, lon=72.86, geometry_wkt=loc_poly.wkt, entity_type="locality", locality_policy="centroid")
        assert res_cent.taz_id == "Z2"
        assert res_cent.mapping_method == "locality_centroid"
