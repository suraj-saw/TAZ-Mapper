# Self-Hosted Pelias Geocoding Stack for India

This folder configures a self-hosted **Pelias** instance exclusively for India using open-source geographical datasets.

## Sources & Licensing

| Dataset | Source URL | License |
|---|---|---|
| OpenStreetMap India Extract | https://download.geofabrik.de/asia/india.html | ODbL 1.0 |
| GeoNames India (`IN.zip`) | https://download.geonames.org/export/dump/ | CC BY 4.0 |
| India PIN Code Directory | https://www.data.gov.in/ | Government Open Data License - India (GODL) |

## Practical System Requirements

For **full India** OSM + GeoNames import:
- **RAM**: Minimum 16 GB (32 GB recommended for indexing)
- **Disk**: ~80–120 GB free SSD space (for PBF extract, LevelDB temp files, Who's On First, Elasticsearch index)
- **CPU**: 4+ cores

For **regional/state extracts** (e.g., `western-zone-latest.osm.pbf` or a single city extract while developing locally):
- **RAM**: 8 GB
- **Disk**: 15–25 GB free

## Setup & Import Steps

1. Prepare data folders:
   ```bash
   mkdir -p pelias/data/openstreetmap pelias/data/geonames pelias/data/whosonfirst pelias/data/placeholder pelias/data/interpolation
   ```

2. Download the India (or regional) OSM PBF extract:
   ```bash
   curl -L https://download.geofabrik.de/asia/india-latest.osm.pbf -o pelias/data/openstreetmap/india-latest.osm.pbf
   ```

3. Start Elasticsearch & Pelias services:
   ```bash
   docker compose --profile pelias up -d
   ```

4. Create the Pelias Elasticsearch schema:
   ```bash
   docker run --rm --network taz-mapper_default \
     -v $(pwd)/pelias/pelias.json:/code/pelias.json:ro \
     pelias/schema:master node scripts/create_index.js
   ```

5. Run GeoNames India importer:
   ```bash
   docker run --rm --network taz-mapper_default \
     -v $(pwd)/pelias/pelias.json:/code/pelias.json:ro \
     -v $(pwd)/pelias/data:/data \
     pelias/geonames:master bin/download IN
   docker run --rm --network taz-mapper_default \
     -v $(pwd)/pelias/pelias.json:/code/pelias.json:ro \
     -v $(pwd)/pelias/data:/data \
     pelias/geonames:master bin/start
   ```

6. Run OpenStreetMap importer:
   ```bash
   docker run --rm --network taz-mapper_default \
     -v $(pwd)/pelias/pelias.json:/code/pelias.json:ro \
     -v $(pwd)/pelias/data:/data \
     pelias/openstreetmap:master bin/start
   ```

7. Verify Pelias is answering India queries:
   ```bash
   curl "http://localhost:4000/v1/search?text=Dumas%20Road,%20Surat&boundary.country=IND"
   ```

> **Note:** Never rely on public Nominatim for bulk OD processing. When Pelias is offline in lightweight local development, `taz-mapper` automatically falls back to the local PostGIS `LocationEntity` gazetteer.
