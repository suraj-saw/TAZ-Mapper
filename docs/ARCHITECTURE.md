# Architecture Documentation — OD-to-TAZ Mapping Platform for India

## 1. High-Level System Architecture

```mermaid
flowchart LR
    UI["React + TypeScript + Tailwind + Leaflet"] --> NGINX["Nginx Reverse Proxy"]
    NGINX --> API["Django + DRF Backend"]
    API --> DB["PostgreSQL + PostGIS"]
    API --> REDIS["Redis Broker"]
    REDIS --> WORKER["Celery Worker"]
    WORKER --> DB
    WORKER --> PELIAS["Pelias Self-Hosted Geocoder (India)"]
    PELIAS --> ES["Elasticsearch"]
    WORKER --> GAZ["Local Gazetteer (OSM / GeoNames / PIN)"]
    GAZ --> DB
```

## 2. Core Geographical Intelligence Pipeline

Every unique normalized location string flows through a 5-stage resolution pipeline:

1. **Normalization (`apps/geo_engine/normalizer.py`)**
   - Unicode NFKC normalization, lowercase, punctuation cleanup.
   - Indian address abbreviation expansion (`Rd` → `road`, `Stn` → `station`, `Rly` → `railway`, `Opp` → `opposite`, `Nr` → `near`, `B/H` → `behind`, `Hosp` → `hospital`, etc.).
   - 6-digit Indian PIN code extraction & Indian state/UT detection.
   - Lightweight Indian phonetic skeleton (`Damas` ↔ `Dumas`).

2. **NLP Entity & Spatial Relation Extraction (`apps/geo_engine/nlp_extractor.py`)**
   - Optional `libpostal` parser + `spaCy` NER (`en_core_web_sm`) + Indian rule fallback.
   - Extracts spatial relation (`near`, `opposite`, `behind`, `beside`, `adjacent`, Hinglish `ke paas`, `ke samne`, `ke peeche`), entity type (`road`, `railway_station`, `mall`, `hospital`, `airport`, `bus_stand`, `landmark`, `locality`), locality, city, state, and PIN code.

3. **Multi-Source Candidate Retrieval (`apps/gazetteer/pelias_client.py` + `apps/geo_engine/resolver.py`)**
   - **Primary**: Self-hosted **Pelias** (`GET /v1/search`) biased to the uploaded TAZ dataset's bounding box and centroid, restricted to `boundary.country=IND`.
   - **Local Gazetteer**: PostGIS `LocationEntity` + `LocationAlias` tables populated from GeoNames (`IN.txt`), OSM GeoJSON extracts, and the India PIN Code Directory (`data.gov.in`).
   - **Secondary Fallback**: Uploaded TAZ polygon centroids are queried *only* if primary sources return no viable candidate, with penalized confidence.

4. **Hybrid Candidate Ranking (`apps/geo_engine/ranker.py`)**
   - Weighted composite score:
     - Name similarity (exact, alias, RapidFuzz WRatio/token_sort, phonetic boost): **0.34**
     - City/State/PIN consistency: **0.20**
     - Entity type compatibility: **0.12**
     - Geographic relevance to TAZ dataset centroid/bbox: **0.16**
     - Spatial compatibility with uploaded TAZ polygons: **0.12**
     - Source reliability & geocoder confidence: **0.06**
   - Ambiguity flag raised automatically when top two distinct locations (> 0.75 km apart) fall within `ambiguity_margin` (default `0.07`).

5. **Spatial Assignment (`apps/geo_engine/spatial_assigner.py`)**
   - Uses Shapely `STRtree` spatial index (plus PostGIS `GiST` index on `TAZBoundary.geometry` in production).
   - **Point**: `point_in_polygon` → shared-boundary ambiguity → `nearest_polygon` (only if within `max_nearest_distance_m`, otherwise `outside_boundary`).
   - **Road (`LineString` / `MultiLineString`)**: `representative_point`, `max_length_overlap`, or `length_weighted`.
   - **Broad Locality (`Polygon` / `MultiPolygon`)**: `centroid`, `max_area_overlap`, or `area_weighted`.
   - Always emits `assignment_method`, `status`, `confidence`, `weighted_assignments`, and uncertainty notes.

## 3. Scalability Strategy (100k – 1M OD Rows)

- **Deduplication**: Extracts unique normalized strings across both Origin and Destination columns before calling geocoding/NLP.
- **Persistent Caching**: `GeocodingCache` keyed by `(normalized_query, context_hash)` ensures repeated descriptions across uploads never trigger redundant geocoding requests.
- **Chunked I/O & Bulk Inserts**: Streams CSV/Excel files in configurable chunks (`OD_CHUNK_SIZE`) and writes `ODRecord` + `MappingResult` via `bulk_create(batch_size=2000)`.
- **Async Background Jobs**: Celery + Redis execute mapping jobs asynchronously while the React frontend polls live progress.
- **Dataset Isolation**: Every `TAZBoundary` and `ODUpload` is strictly foreign-keyed to `TAZDataset.id`.
