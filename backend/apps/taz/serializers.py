from rest_framework import serializers
from .models import TAZBoundary, TAZDataset


class TAZDatasetSerializer(serializers.ModelSerializer):
    class Meta:
        model = TAZDataset
        fields = [
            "id",
            "dataset_name",
            "description",
            "uploaded_by",
            "uploaded_at",
            "source_filename",
            "coordinate_reference_system",
            "feature_count",
            "valid_feature_count",
            "invalid_feature_count",
            "bounds",
            "centroid_lat",
            "centroid_lon",
            "id_field",
            "name_field",
            "default_state",
            "default_city",
            "processing_status",
            "error_message",
        ]
        read_only_fields = [
            "id",
            "uploaded_at",
            "feature_count",
            "valid_feature_count",
            "invalid_feature_count",
            "bounds",
            "centroid_lat",
            "centroid_lon",
            "processing_status",
            "error_message",
        ]


class TAZBoundarySerializer(serializers.ModelSerializer):
    class Meta:
        model = TAZBoundary
        fields = [
            "id",
            "taz_id",
            "taz_name",
            "centroid_lat",
            "centroid_lon",
            "area_sq_km",
            "properties",
        ]
