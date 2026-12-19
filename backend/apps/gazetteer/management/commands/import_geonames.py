"""Import GeoNames India dump (IN.txt) into LocationEntity and LocationAlias."""
import csv
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from apps.gazetteer.models import LocationAlias, LocationEntity
from apps.geo_engine.normalizer import normalize_for_matching

# GeoNames feature code -> internal entity_type
FEATURE_CODE_MAP = {
    "PPL": "locality",
    "PPLA": "city",
    "PPLA2": "city",
    "PPLA3": "locality",
    "PPLX": "locality",
    "PPLC": "city",
    "PPLG": "city",
    "RSTN": "railway_station",
    "AIRP": "airport",
    "HOSP": "hospital",
    "MALL": "mall",
    "ADM1": "state",
    "ADM2": "district",
    "RD": "road",
}


class Command(BaseCommand):
    help = "Import GeoNames India tab-delimited dump (IN.txt) preserving geonameid & CC BY 4.0 license."

    def add_arguments(self, parser):
        parser.add_argument("filepath", type=str, help="Path to GeoNames IN.txt file")
        parser.add_argument("--batch-size", type=int, default=2000)

    def handle(self, *args, **options):
        path = Path(options["filepath"])
        if not path.exists():
            raise CommandError(f"File not found: {path}")

        batch_size = options["batch_size"]
        created = 0
        aliases_created = 0

        with open(path, "r", encoding="utf-8", errors="ignore") as f:
            reader = csv.reader(f, delimiter="\t")
            for row in reader:
                if len(row) < 15:
                    continue
                geonameid, name, asciiname, alternatenames = row[0], row[1], row[2], row[3]
                try:
                    lat, lon = float(row[4]), float(row[5])
                except ValueError:
                    continue
                fclass, fcode, country_code = row[6], row[7], row[8]
                if country_code != "IN":
                    continue
                entity_type = FEATURE_CODE_MAP.get(fcode, "landmark" if fclass == "S" else "locality")
                display = (asciiname or name).strip()
                norm = normalize_for_matching(display)
                if not norm:
                    continue

                entity, was_created = LocationEntity.objects.update_or_create(
                    source="geonames",
                    source_identifier=str(geonameid),
                    defaults={
                        "normalized_name": norm,
                        "display_name": display[:255],
                        "entity_type": entity_type,
                        "latitude": lat,
                        "longitude": lon,
                        "country_code": "IN",
                        "license": "CC BY 4.0 (GeoNames)",
                        "importance": 0.7 if fclass == "P" else 0.55,
                        "metadata": {"feature_class": fclass, "feature_code": fcode},
                    },
                )
                if was_created:
                    created += 1

                if alternatenames:
                    alias_objs = []
                    for alt in alternatenames.split(",")[:10]:
                        alt_clean = alt.strip()
                        alt_norm = normalize_for_matching(alt_clean)
                        if alt_clean and alt_norm and alt_norm != norm:
                            alias_objs.append(
                                LocationAlias(
                                    location_entity=entity,
                                    alias=alt_clean[:255],
                                    normalized_alias=alt_norm[:255],
                                    language="multi",
                                    source="geonames",
                                )
                            )
                    if alias_objs:
                        LocationAlias.objects.bulk_create(alias_objs, ignore_conflicts=True)
                        aliases_created += len(alias_objs)

                if created and created % batch_size == 0:
                    self.stdout.write(f"Imported {created} GeoNames entities...")

        self.stdout.write(self.style.SUCCESS(f"Done. Created {created} entities and {aliases_created} aliases from GeoNames."))
