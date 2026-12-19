"""Integration tests covering:
- Persistent GeocodingCache deduplication & hit counting
- End-to-end OD Excel/CSV batch processing & export column preservation
- Strict TAZ dataset isolation
"""
import io
import pandas as pd
import pytest

from apps.gazetteer.models import GeocodingCache, LocationEntity
from apps.geo_engine.resolver import LocationResolver
from apps.od_mapping.exporter import APPENDED_COLUMNS, build_enriched_dataframe
from apps.od_mapping.models import ODUpload
from apps.od_mapping.pipeline import process_od_upload
from apps.taz.importer import import_taz_geojson
from apps.taz.models import TAZDataset


SYNTHETIC_TAZ_A = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"TAZ_ID": "101", "TAZ_NAME": "North Sector"},
            "geometry": {"type": "Polygon", "coordinates": [[[72.80, 21.15], [72.85, 21.15], [72.85, 21.20], [72.80, 21.20], [72.80, 21.15]]]},
        },
        {
            "type": "Feature",
            "properties": {"TAZ_ID": "102", "TAZ_NAME": "South Sector"},
            "geometry": {"type": "Polygon", "coordinates": [[[72.80, 21.10], [72.85, 21.10], [72.85, 21.15], [72.80, 21.15], [72.80, 21.10]]]},
        },
    ],
}

SYNTHETIC_TAZ_B = {
    "type": "FeatureCollection",
    "features": [
        {
            "type": "Feature",
            "properties": {"TAZ_ID": "901", "TAZ_NAME": "Alpha Zone"},
            "geometry": {"type": "Polygon", "coordinates": [[[73.80, 18.50], [73.90, 18.50], [73.90, 18.60], [73.80, 18.60], [73.80, 18.50]]]},
        }
    ],
}


@pytest.mark.django_db
class TestPipelineAndIsolation:
    def test_geocoding_cache_reuses_unique_entries(self):
        ds = TAZDataset.objects.create(dataset_name="Test City A", default_state="Gujarat", default_city="TestCity")
        import_taz_geojson(ds, SYNTHETIC_TAZ_A)

        LocationEntity.objects.create(
            normalized_name="central station",
            display_name="Central Station",
            entity_type="railway_station",
            latitude=21.175,
            longitude=72.825,
            city="TestCity",
            state="Gujarat",
            source="osm",
            source_identifier="way/1001",
            license="ODbL 1.0",
        )

        resolver = LocationResolver(dataset=ds, use_cache=True)
        _, hit1 = resolver.resolve_one("Near Central Stn, TestCity")
        _, hit2 = resolver.resolve_one("near central station, testcity")
        assert hit1 is False
        assert hit2 is True

        cache_entry = GeocodingCache.objects.first()
        assert cache_entry is not None
        assert cache_entry.hit_count >= 2

    def test_excel_pipeline_deduplicates_and_preserves_rows(self, tmp_path):
        ds = TAZDataset.objects.create(dataset_name="Synthetic Study", default_state="Gujarat", default_city="TestCity")
        import_taz_geojson(ds, SYNTHETIC_TAZ_A)

        LocationEntity.objects.create(
            normalized_name="north market",
            display_name="North Market",
            entity_type="landmark",
            latitude=21.18,
            longitude=72.82,
            city="TestCity",
            state="Gujarat",
            source="osm",
            source_identifier="node/1",
        )
        LocationEntity.objects.create(
            normalized_name="south plaza",
            display_name="South Plaza",
            entity_type="mall",
            latitude=21.12,
            longitude=72.82,
            city="TestCity",
            state="Gujarat",
            source="osm",
            source_identifier="node/2",
        )

        # Create synthetic Excel with duplicate OD descriptions
        xlsx_path = tmp_path / "od_sample.xlsx"
        df = pd.DataFrame([
            {"TripID": "T1", "Origin": "North Market, TestCity", "Destination": "South Plaza, TestCity", "Trips": 120},
            {"TripID": "T2", "Origin": "north market, testcity", "Destination": "South Plaza, TestCity", "Trips": 80},
            {"TripID": "T3", "Origin": "South Plaza, TestCity", "Destination": "North Market, TestCity", "Trips": 50},
        ])
        df.to_excel(xlsx_path, index=False)

        upload = ODUpload.objects.create(
            dataset=ds,
            filename="od_sample.xlsx",
            file_path=str(xlsx_path),
            file_format="xlsx",
            origin_column="Origin",
            destination_column="Destination",
        )
        process_od_upload(upload)
        upload.refresh_from_db()

        assert upload.processing_status == "completed"
        assert upload.total_rows == 3
        # Only 2 unique normalized descriptions across 6 cells!
        assert upload.unique_locations == 2
        assert upload.mapped_records == 3

        enriched = build_enriched_dataframe(upload)
        assert len(enriched) == 3
        for col in APPENDED_COLUMNS:
            assert col in enriched.columns
        assert list(enriched["TripID"]) == ["T1", "T2", "T3"]
        assert enriched.loc[0, "Origin_TAZ_ID"] == "101"
        assert enriched.loc[0, "Destination_TAZ_ID"] == "102"

    def test_dataset_isolation(self):
        ds_a = TAZDataset.objects.create(dataset_name="City A")
        ds_b = TAZDataset.objects.create(dataset_name="City B")
        import_taz_geojson(ds_a, SYNTHETIC_TAZ_A)
        import_taz_geojson(ds_b, SYNTHETIC_TAZ_B)

        assert ds_a.boundaries.count() == 2
        assert ds_b.boundaries.count() == 1
        assert list(ds_a.boundaries.values_list("taz_id", flat=True)) == ["101", "102"]
        assert list(ds_b.boundaries.values_list("taz_id", flat=True)) == ["901"]
