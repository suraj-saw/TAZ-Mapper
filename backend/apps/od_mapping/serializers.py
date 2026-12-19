from rest_framework import serializers
from .models import MappingResult, ODUpload


class ODUploadSerializer(serializers.ModelSerializer):
    dataset_name = serializers.CharField(source="dataset.dataset_name", read_only=True)

    class Meta:
        model = ODUpload
        fields = [
            "id",
            "dataset",
            "dataset_name",
            "filename",
            "file_format",
            "sheet_name",
            "origin_column",
            "destination_column",
            "available_columns",
            "context_state",
            "context_city",
            "road_policy",
            "locality_policy",
            "max_nearest_distance_m",
            "total_rows",
            "unique_locations",
            "cache_hits",
            "resolved_locations",
            "mapped_records",
            "ambiguous_records",
            "unmatched_records",
            "outside_records",
            "method_breakdown",
            "confidence_breakdown",
            "processing_status",
            "progress_percent",
            "current_stage",
            "processing_time_seconds",
            "celery_task_id",
            "error_message",
            "uploaded_at",
            "completed_at",
        ]
        read_only_fields = [
            "id",
            "total_rows",
            "unique_locations",
            "cache_hits",
            "resolved_locations",
            "mapped_records",
            "ambiguous_records",
            "unmatched_records",
            "outside_records",
            "method_breakdown",
            "confidence_breakdown",
            "processing_status",
            "progress_percent",
            "current_stage",
            "processing_time_seconds",
            "celery_task_id",
            "error_message",
            "uploaded_at",
            "completed_at",
        ]


class MappingResultSerializer(serializers.ModelSerializer):
    row_index = serializers.IntegerField(source="od_record.row_index", read_only=True)
    original_origin = serializers.CharField(source="od_record.original_origin", read_only=True)
    original_destination = serializers.CharField(source="od_record.original_destination", read_only=True)
    origin_taz_id = serializers.CharField(source="origin_taz.taz_id", read_only=True, default=None)
    origin_taz_name = serializers.CharField(source="origin_taz.taz_name", read_only=True, default=None)
    destination_taz_id = serializers.CharField(source="destination_taz.taz_id", read_only=True, default=None)
    destination_taz_name = serializers.CharField(source="destination_taz.taz_name", read_only=True, default=None)

    class Meta:
        model = MappingResult
        fields = [
            "id",
            "row_index",
            "original_origin",
            "original_destination",
            "origin_taz_id",
            "origin_taz_name",
            "origin_resolved_name",
            "origin_lat",
            "origin_lon",
            "origin_confidence",
            "origin_mapping_method",
            "origin_status",
            "origin_weighted_assignments",
            "origin_notes",
            "destination_taz_id",
            "destination_taz_name",
            "destination_resolved_name",
            "destination_lat",
            "destination_lon",
            "destination_confidence",
            "destination_mapping_method",
            "destination_status",
            "destination_weighted_assignments",
            "destination_notes",
            "resolution_status",
        ]
