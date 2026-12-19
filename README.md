# AI-Powered Origin-Destination to TAZ Mapping Platform for India

A scalable full-stack geospatial web application that automatically maps informal Origin and Destination (OD) location descriptions from Excel/CSV files to user-uploaded Traffic Analysis Zone (TAZ) polygons across India.

## Features

- **Geospatial Entity Resolution** (not naive string matching): combines Indian address normalization, NLP entity/relation extraction (`spaCy` + optional `libpostal`), self-hosted **Pelias** geocoding, local **OSM / GeoNames / India PIN Code** gazetteer, and **RapidFuzz + phonetic** hybrid candidate ranking.
- **Dynamic TAZ Datasets & Isolation**: upload any city/region TAZ GeoJSON (`FeatureCollection`). Never hardcodes any city's TAZ IDs or names. Every dataset is isolated by UUID.
- **Configurable Ambiguous-Location Policies**:
  - **Roads (`LineString`)**: `representative_point`, `max_length_overlap`, or `length_weighted` multi-TAZ distribution.
  - **Broad Localities (`Polygon`)**: `centroid`, `max_area_overlap`, or `area_weighted` multi-TAZ distribution.
  - **Nearest-polygon fallback** with configurable distance threshold (points beyond threshold are flagged `outside_boundary`).
- **Scalable Deduplicated Pipeline**: extracts unique normalized locations across Origin + Destination columns, checks persistent `GeocodingCache`, runs Celery/Redis background jobs, and bulk-writes results.
- **Interactive Dashboard & Map**: React + TypeScript + Tailwind CSS + Leaflet frontend displaying TAZ polygons, mapped OD points, KPI cards, method/confidence breakdowns, and filterable tables.
- **Complete Export**: downloads the original Excel/CSV preserving every original row and column verbatim with all 13 appended TAZ mapping columns (plus an optional `Weighted_TAZ_Assignments` sheet/CSV).

## Project Structure

```
taz-mapper/
├── backend/
│   ├── config/                # Django settings, URLs, Celery app, WSGI/ASGI
│   ├── apps/
│   │   ├── geo_engine/        # normalizer, nlp_extractor, ranker, spatial_assigner, resolver
│   │   ├── taz/               # TAZDataset, TAZBoundary, GeoJSON importer & API
│   │   ├── gazetteer/         # LocationEntity, LocationAlias, GeocodingCache, Pelias client & importers
│   │   └── od_mapping/        # ODUpload, ODRecord, MappingResult, batch pipeline, exporter & Celery tasks
│   ├── tests/                 # Pytest unit & integration tests
│   ├── Dockerfile
│   └── requirements.txt
├── frontend/                  # React + TypeScript + Vite + Tailwind + Leaflet
├── pelias/                    # Self-hosted Pelias India config & setup guide
├── nginx/                     # Reverse proxy config
├── docs/ARCHITECTURE.md       # System architecture & pipeline documentation
├── docker-compose.yml         # PostGIS, Redis, Django, Celery, Frontend, Nginx (+ optional Pelias profile)
└── .env.example               # Environment configuration template
```

## Quick Start (Docker Compose)

1. Copy environment template:
   ```bash
   cp .env.example .env
   ```

2. Build and start the core stack (PostGIS, Redis, Django, Celery, React, Nginx):
   ```bash
   docker compose up --build -d
   ```

3. Open the application:
   - Frontend: http://localhost
   - Backend API health check: http://localhost/api/health/
   - Django Admin: http://localhost/admin/

4. *(Optional)* Start the self-hosted **Pelias** geocoding stack for India:
   See [pelias/README.md](pelias/README.md) for system requirements and OSM/GeoNames import steps.
   ```bash
   docker compose --profile pelias up -d
   ```

## Importing Local Reference Gazetteer Data

You can also import India open datasets directly into PostgreSQL/PostGIS:

```bash
# GeoNames India (IN.txt)
docker compose exec backend python manage.py import_geonames /path/to/IN.txt

# India PIN Code Directory CSV (data.gov.in)
docker compose exec backend python manage.py import_pincode_directory /path/to/pincode.csv

# OpenStreetMap GeoJSON extract (points, roads, locality polygons)
docker compose exec backend python manage.py import_osm_geojson /path/to/osm_extract.geojson --city "Surat" --state "Gujarat"
```

## Running Unit & Integration Tests

Inside the backend container (or any Python 3.11+ environment with `backend/requirements.txt` installed):

```bash
cd backend
pytest -v
```

> Note: `pytest.ini` configures `USE_POSTGIS=false`, `PELIAS_ENABLED=false`, and `CELERY_TASK_ALWAYS_EAGER=true` so the full suite runs fast and hermetically using SQLite + Shapely STRtree.

## License Notes for Reference Data

- **OpenStreetMap**: ODbL 1.0 — https://download.geofabrik.de/asia/india.html
- **GeoNames**: CC BY 4.0 — https://download.geonames.org/export/dump/
- **India PIN Code Directory**: GODL-India — https://www.data.gov.in/
