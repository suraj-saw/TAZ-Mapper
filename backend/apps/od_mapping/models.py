import uuid
from django.db import models
from apps.taz.models import TAZBoundary, TAZDataset


class ODUpload(models.Model):
    """Tracks an uploaded Origin-Destination Excel/CSV job scoped to a specific TAZDataset."""

    STATUS_CHOICES = [
        ("uploaded", "Uploaded"),
        ("queued", "Queued"),
        ("processing", "Processing"),
        ("completed", "Completed"),
        ("failed", "Failed"),
    ]

    ROAD_POLICY_CHOICES = [
        ("representative_point", "Representative Point"),
        ("max_length_overlap", "Maximum Road-Length Overlap"),
        ("length_weighted", "Length-Weighted Distribution"),
    ]

    LOCALITY_POLICY_CHOICES = [
        ("centroid", "Locality Centroid"),
        ("max_area_overlap", "Maximum Polygon Overlap"),
        ("area_weighted", "Area-Weighted Distribution"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dataset = models.ForeignKey(TAZDataset, on_delete=models.CASCADE, related_name="od_uploads")
    filename = models.CharField(max_length=255)
    file_path = models.CharField(max_length=512)
    file_format = models.CharField(max_length=16, default="xlsx")
    sheet_name = models.CharField(max_length=128, blank=True, default="")
    origin_column = models.CharField(max_length=150)
    destination_column = models.CharField(max_length=150)
    available_columns = models.JSONField(default=list, blank=True)

    # Geographical context & spatial policy configuration
    context_state = models.CharField(max_length=100, blank=True, default="")
    context_city = models.CharField(max_length=100, blank=True, default="")
    road_policy = models.CharField(max_length=32, choices=ROAD_POLICY_CHOICES, default="max_length_overlap")
    locality_policy = models.CharField(max_length=32, choices=LOCALITY_POLICY_CHOICES, default="max_area_overlap")
    max_nearest_distance_m = models.FloatField(default=1500.0)

    # Progress & summary statistics
    total_rows = models.PositiveIntegerField(default=0)
    unique_locations = models.PositiveIntegerField(default=0)
    cache_hits = models.PositiveIntegerField(default=0)
    resolved_locations = models.PositiveIntegerField(default=0)
    mapped_records = models.PositiveIntegerField(default=0)
    ambiguous_records = models.PositiveIntegerField(default=0)
    unmatched_records = models.PositiveIntegerField(default=0)
    outside_records = models.PositiveIntegerField(default=0)
    method_breakdown = models.JSONField(default=dict, blank=True)
    confidence_breakdown = models.JSONField(default=dict, blank=True)

    processing_status = models.CharField(max_length=32, choices=STATUS_CHOICES, default="uploaded", db_index=True)
    progress_percent = models.FloatField(default=0.0)
    current_stage = models.CharField(max_length=255, blank=True, default="Uploaded")
    processing_time_seconds = models.FloatField(null=True, blank=True)
    celery_task_id = models.CharField(max_length=128, blank=True, default="")
    error_message = models.TextField(blank=True, default="")

    uploaded_at = models.DateTimeField(auto_now_add=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ["-uploaded_at"]
        indexes = [
            models.Index(fields=["dataset", "processing_status"]),
            models.Index(fields=["uploaded_at"]),
        ]

    def __str__(self):
        return f"{self.filename} -> {self.dataset.dataset_name} ({self.processing_status})"


class ODRecord(models.Model):
    """Single row from an uploaded OD file preserving original input values."""

    id = models.BigAutoField(primary_key=True)
    upload = models.ForeignKey(ODUpload, on_delete=models.CASCADE, related_name="records")
    row_index = models.PositiveIntegerField(db_index=True)
    original_origin = models.TextField(blank=True, default="")
    original_destination = models.TextField(blank=True, default="")
    normalized_origin = models.CharField(max_length=512, blank=True, default="", db_index=True)
    normalized_destination = models.CharField(max_length=512, blank=True, default="", db_index=True)
    origin_taz = models.ForeignKey(
        TAZBoundary, on_delete=models.SET_NULL, null=True, blank=True, related_name="origin_records"
    )
    destination_taz = models.ForeignKey(
        TAZBoundary, on_delete=models.SET_NULL, null=True, blank=True, related_name="destination_records"
    )
    extra_data = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["row_index"]
        indexes = [
            models.Index(fields=["upload", "row_index"]),
            models.Index(fields=["upload", "normalized_origin"]),
            models.Index(fields=["upload", "normalized_destination"]),
        ]


class MappingResult(models.Model):
    """Resolved TAZ assignment, confidence, method, and uncertainty metadata for an ODRecord."""

    STATUS_CHOICES = [
        ("mapped", "Mapped"),
        ("ambiguous", "Ambiguous"),
        ("outside_boundary", "Outside Boundary"),
        ("unmatched", "Unmatched"),
        ("invalid_geometry", "Invalid Geometry"),
        ("partial", "Partial"),
    ]

    id = models.BigAutoField(primary_key=True)
    upload = models.ForeignKey(ODUpload, on_delete=models.CASCADE, related_name="mapping_results")
    od_record = models.OneToOneField(ODRecord, on_delete=models.CASCADE, related_name="mapping_result")

    origin_taz = models.ForeignKey(
        TAZBoundary, on_delete=models.SET_NULL, null=True, blank=True, related_name="mapped_origins"
    )
    destination_taz = models.ForeignKey(
        TAZBoundary, on_delete=models.SET_NULL, null=True, blank=True, related_name="mapped_destinations"
    )

    origin_resolved_name = models.CharField(max_length=255, blank=True, default="")
    origin_lat = models.FloatField(null=True, blank=True)
    origin_lon = models.FloatField(null=True, blank=True)
    origin_confidence = models.FloatField(default=0.0)
    origin_mapping_method = models.CharField(max_length=64, blank=True, default="")
    origin_status = models.CharField(max_length=32, choices=STATUS_CHOICES, default="unmatched", db_index=True)
    origin_weighted_assignments = models.JSONField(default=list, blank=True)
    origin_notes = models.TextField(blank=True, default="")

    destination_resolved_name = models.CharField(max_length=255, blank=True, default="")
    destination_lat = models.FloatField(null=True, blank=True)
    destination_lon = models.FloatField(null=True, blank=True)
    destination_confidence = models.FloatField(default=0.0)
    destination_mapping_method = models.CharField(max_length=64, blank=True, default="")
    destination_status = models.CharField(max_length=32, choices=STATUS_CHOICES, default="unmatched", db_index=True)
    destination_weighted_assignments = models.JSONField(default=list, blank=True)
    destination_notes = models.TextField(blank=True, default="")

    resolution_status = models.CharField(max_length=32, choices=STATUS_CHOICES, default="unmatched", db_index=True)

    class Meta:
        indexes = [
            models.Index(fields=["upload", "resolution_status"]),
            models.Index(fields=["upload", "origin_status"]),
            models.Index(fields=["upload", "destination_status"]),
        ]
