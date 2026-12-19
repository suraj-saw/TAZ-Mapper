import json
import logging
from shapely import wkt as shapely_wkt
from shapely.geometry import mapping
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from .importer import detect_property_fields, import_taz_geojson, load_geojson_from_bytes
from .models import TAZBoundary, TAZDataset
from .serializers import TAZBoundarySerializer, TAZDatasetSerializer

logger = logging.getLogger(__name__)


class TAZDatasetViewSet(viewsets.ModelViewSet):
    """CRUD + GeoJSON upload, preview, and map export endpoints for TAZ datasets."""

    queryset = TAZDataset.objects.all()
    serializer_class = TAZDatasetSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]

    @action(detail=False, methods=["post"], url_path="preview")
    def preview_geojson(self, request):
        """Inspect uploaded GeoJSON and return detected property fields before import."""
        upload = request.FILES.get("file")
        if not upload:
            return Response({"error": "No GeoJSON file provided."}, status=status.HTTP_400_BAD_REQUEST)
        try:
            data = load_geojson_from_bytes(upload.read())
        except Exception as exc:
            return Response({"error": f"Invalid JSON/GeoJSON: {exc}"}, status=status.HTTP_400_BAD_REQUEST)

        features = data.get("features") or []
        keys, guessed_id, guessed_name = detect_property_fields(features)
        sample_props = [f.get("properties") or {} for f in features[:5]]
        return Response({
            "type": data.get("type"),
            "feature_count": len(features),
            "properties_keys": keys,
            "guessed_id_field": guessed_id,
            "guessed_name_field": guessed_name,
            "sample_properties": sample_props,
        })

    @action(detail=False, methods=["post"], url_path="upload")
    def upload_geojson(self, request):
        """Validate and import a TAZ GeoJSON file into an isolated TAZDataset."""
        upload = request.FILES.get("file")
        if not upload:
            return Response({"error": "No GeoJSON file provided under key 'file'."}, status=status.HTTP_400_BAD_REQUEST)

        dataset_name = request.data.get("dataset_name") or upload.name.rsplit(".", 1)[0]
        id_field = request.data.get("id_field") or None
        name_field = request.data.get("name_field") or None
        default_state = request.data.get("default_state", "")
        default_city = request.data.get("default_city", "")
        description = request.data.get("description", "")

        try:
            geojson_data = load_geojson_from_bytes(upload.read())
        except Exception as exc:
            return Response({"error": f"Failed to parse GeoJSON: {exc}"}, status=status.HTTP_400_BAD_REQUEST)

        dataset = TAZDataset.objects.create(
            dataset_name=dataset_name,
            description=description,
            source_filename=upload.name,
            default_state=default_state,
            default_city=default_city,
            processing_status="pending",
        )
        try:
            dataset = import_taz_geojson(dataset, geojson_data, id_field=id_field, name_field=name_field)
        except ValueError as exc:
            return Response({"error": str(exc), "dataset_id": str(dataset.id)}, status=status.HTTP_400_BAD_REQUEST)
        except Exception as exc:
            logger.exception("Unexpected error importing TAZ dataset %s", dataset.id)
            dataset.processing_status = "failed"
            dataset.error_message = str(exc)
            dataset.save(update_fields=["processing_status", "error_message"])
            return Response(
                {"error": f"Import failed: {exc}", "dataset_id": str(dataset.id)},
                status=status.HTTP_500_INTERNAL_SERVER_ERROR,
            )

        return Response(TAZDatasetSerializer(dataset).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["get"], url_path="boundaries")
    def boundaries(self, request, pk=None):
        """Return paginated TAZ boundary records for this dataset."""
        dataset = self.get_object()
        qs = TAZBoundary.objects.filter(dataset=dataset)
        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(TAZBoundarySerializer(page, many=True).data)
        return Response(TAZBoundarySerializer(qs, many=True).data)

    @action(detail=True, methods=["get"], url_path="geojson")
    def export_geojson(self, request, pk=None):
        """Return TAZ polygons as GeoJSON FeatureCollection for Leaflet map rendering."""
        dataset = self.get_object()
        features = []
        for b in TAZBoundary.objects.filter(dataset=dataset):
            wkt_str = b.get_wkt()
            if not wkt_str:
                continue
            geom = shapely_wkt.loads(wkt_str)
            features.append({
                "type": "Feature",
                "properties": {
                    "taz_id": b.taz_id,
                    "taz_name": b.taz_name,
                    "area_sq_km": b.area_sq_km,
                    "centroid_lat": b.centroid_lat,
                    "centroid_lon": b.centroid_lon,
                },
                "geometry": json.loads(json.dumps(mapping(geom))),
            })
        return Response({
            "type": "FeatureCollection",
            "features": features,
            "metadata": {
                "dataset_id": str(dataset.id),
                "dataset_name": dataset.dataset_name,
                "bounds": dataset.bounds,
                "centroid": [dataset.centroid_lat, dataset.centroid_lon],
            },
        })
