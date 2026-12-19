"""Import OpenStreetMap GeoJSON extracts (points, roads/LineStrings, locality polygons) into LocationEntity."""
import json
from pathlib import Path
from django.core.management.base import BaseCommand, CommandError
from shapely.geometry import shape
from apps.gazetteer.models import LocationAlias, LocationEntity
from apps.geo_engine.normalizer import normalize_for_matching


def _infer_osm_type(props: dict) -> str:
    if props.get("highway"):
        return "road"
    if props.get("railway") in ("station", "halt", "tram_stop", "subway_entrance"):
        return "railway_station"
    if props.get("shop") == "mall" or props.get("amenity") == "marketplace":
        return "mall"
    if props.get("amenity") in ("hospital", "clinic"):
        return "hospital"
    if props.get("aeroway") == "aerodrome":
        return "airport"
    if props.get("amenity") == "bus_station":
        return "bus_stand"
    if props.get("place") in ("suburb", "neighbourhood", "quarter", "village", "hamlet", "locality"):
        return "locality"
    if props.get("place") in ("city", "town"):
        return "city"
    return "landmark"


class Command(BaseCommand):
    help = "Import an OSM GeoJSON extract preserving osm_id, geometries (Point/LineString/Polygon), multilingual aliases, and ODbL license."

    def add_arguments(self, parser):
        parser.add_argument("filepath", type=str, help="Path to OSM GeoJSON file")
        parser.add_argument("--city", type=str, default="")
        parser.add_argument("--state", type=str, default="")

    def handle(self, *args, **options):
        path = Path(options["filepath"])
        if not path.exists():
            raise CommandError(f"File not found: {path}")

        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)

        features = data.get("features") or []
        imported = 0
        for idx, feat in enumerate(features, start=1):
            props = feat.get("properties") or {}
            geom_raw = feat.get("geometry")
            name = str(props.get("name") or props.get("name:en") or "").strip()
            if not name or not geom_raw:
                continue

            try:
                geom = shape(geom_raw)
                rep = geom.representative_point()
            except Exception:
                continue

            osm_id = str(props.get("@id") or props.get("osm_id") or props.get("id") or f"feat_{idx}")
            entity_type = _infer_osm_type(props)
            norm = normalize_for_matching(name)

            entity, _ = LocationEntity.objects.update_or_create(
                source="osm",
                source_identifier=osm_id[:128],
                defaults={
                    "normalized_name": norm[:255],
                    "display_name": name[:255],
                    "entity_type": entity_type,
                    "latitude": round(rep.y, 6),
                    "longitude": round(rep.x, 6),
                    "geometry_wkt": geom.wkt if geom.geom_type in ("LineString", "MultiLineString", "Polygon", "MultiPolygon") else "",
                    "city": str(props.get("addr:city") or options["city"]).strip()[:150],
                    "state": str(props.get("addr:state") or options["state"]).strip()[:150],
                    "pincode": str(props.get("addr:postcode") or "").strip()[:10],
                    "country_code": "IN",
                    "license": "ODbL 1.0 (OpenStreetMap)",
                    "importance": 0.75,
                    "metadata": {k: v for k, v in props.items() if k in ("highway", "railway", "amenity", "shop", "place")},
                },
            )

            # Import multilingual aliases (name:hi, name:gu, alt_name, etc.)
            alias_objs = []
            for key, val in props.items():
                if (key.startswith("name:") or key in ("alt_name", "old_name", "loc_name", "short_name")) and val:
                    lang = key.split(":", 1)[1] if ":" in key else "en"
                    for part in str(val).split(";"):
                        part = part.strip()
                        pnorm = normalize_for_matching(part)
                        if part and pnorm and pnorm != norm:
                            alias_objs.append(
                                LocationAlias(
                                    location_entity=entity,
                                    alias=part[:255],
                                    normalized_alias=pnorm[:255],
                                    language=lang[:16],
                                    source="osm",
                                )
                            )
            if alias_objs:
                LocationAlias.objects.bulk_create(alias_objs, ignore_conflicts=True)
            imported += 1

        self.stdout.write(self.style.SUCCESS(f"Imported {imported} OSM entities from {path.name}."))
