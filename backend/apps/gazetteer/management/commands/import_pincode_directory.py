"""Import India PIN Code Directory CSV (from data.gov.in) into LocationEntity."""
import csv
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from apps.gazetteer.models import LocationEntity
from apps.geo_engine.normalizer import normalize_for_matching


class Command(BaseCommand):
    help = "Import India Post PIN Code Directory CSV preserving source identifiers & GODL license."

    def add_arguments(self, parser):
        parser.add_argument("filepath", type=str, help="Path to India PIN code directory CSV file")

    def handle(self, *args, **options):
        path = Path(options["filepath"])
        if not path.exists():
            raise CommandError(f"File not found: {path}")

        imported = 0
        skipped = 0
        with open(path, "r", encoding="utf-8-sig", errors="ignore") as f:
            reader = csv.DictReader(f)
            for idx, row in enumerate(reader, start=1):
                lower = {k.strip().lower(): (v or "").strip() for k, v in row.items() if k}
                pincode = lower.get("pincode") or lower.get("pin_code") or ""
                office = lower.get("officename") or lower.get("office_name") or lower.get("post_office") or ""
                district = lower.get("district") or lower.get("districtname") or ""
                state = lower.get("statename") or lower.get("state") or ""
                lat_raw = lower.get("latitude") or ""
                lon_raw = lower.get("longitude") or ""

                try:
                    lat = float(lat_raw)
                    lon = float(lon_raw)
                except ValueError:
                    skipped += 1
                    continue

                if not (6.0 <= lat <= 38.0 and 68.0 <= lon <= 98.0):
                    skipped += 1
                    continue

                display = office or f"PIN {pincode}"
                source_id = f"{pincode}:{normalize_for_matching(office) or idx}"
                LocationEntity.objects.update_or_create(
                    source="india_pincode",
                    source_identifier=source_id[:128],
                    defaults={
                        "normalized_name": normalize_for_matching(display)[:255],
                        "display_name": display[:255],
                        "entity_type": "pincode",
                        "latitude": lat,
                        "longitude": lon,
                        "city": district.title()[:150],
                        "district": district.title()[:150],
                        "state": state.title()[:150],
                        "pincode": pincode[:10],
                        "country_code": "IN",
                        "license": "GODL-India (data.gov.in)",
                        "importance": 0.6,
                    },
                )
                imported += 1

        self.stdout.write(self.style.SUCCESS(f"Imported {imported} India PIN code records (skipped {skipped} without valid India coords)."))
