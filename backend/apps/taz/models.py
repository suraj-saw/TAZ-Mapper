import uuid
from django.conf import settings
from django.db import models

if settings.USE_POSTGIS:
    from django.contrib.gis.db import models as gis_models


class TAZDataset(models.Model):
    """Represents an isolated user-uploaded TAZ GeoJSON dataset."""

    STATUS_CHOICES = [
        ("pending", "Pending"),
        ("validating", "Validating"),
        ("importing", "Importing"),
        ("ready", "Ready"),
        ("failed", "Failed"),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    dataset_name = models.CharField(max_length=255)
    description = models.TextField(blank=True, default="")
    uploaded_by = models.CharField(max_length=150, blank=True, default="anonymous")
    uploaded_at = models.DateTimeField(auto_now_add=True)
    source_filename = models.CharField(max_length=255, blank=True, default="")
    coordinate_reference_system = models.CharField(max_length=64, default="EPSG:4326")
    feature_count = models.PositiveIntegerField(default=0)
    valid_feature_count = models.PositiveIntegerField(default=0)
    invalid_feature_count = models.PositiveIntegerField(default=0)
    # Bounding box [min_lon, min_lat, max_lon, max_lat] in EPSG:4326
    bounds = models.JSONField(default=list, blank=True)
    centroid_lat = models.FloatField(null=True, blank=True)
    centroid_lon = models.FloatField(null=True, blank=True)
    id_field = models.CharField(max_length=100, default="TAZ_ID")
    name_field = models.CharField(max_length=100, default="TAZ_NAME")
    default_state = models.CharField(max_length=100, blank=True, default="")
    default_city = models.CharField(max_length=100, blank=True, default="")
    processing_status = models.CharField(max_length=32, choices=STATUS_CHOICES, default="pending")
    error_message = models.TextField(blank=True, default="")
    metadata = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["-uploaded_at"]
        indexes = [
            models.Index(fields=["processing_status"]),
            models.Index(fields=["uploaded_at"]),
        ]

    def __str__(self):
        return f"{self.dataset_name} ({self.feature_count} zones)"


class TAZBoundary(models.Model):
    """Individual Traffic Analysis Zone polygon belonging to a TAZDataset."""

    id = models.BigAutoField(primary_key=True)
    dataset = models.ForeignKey(TAZDataset, on_delete=models.CASCADE, related_name="boundaries")
    taz_id = models.CharField(max_length=64, db_index=True)
    taz_name = models.CharField(max_length=255, blank=True, default="", db_index=True)
    if settings.USE_POSTGIS:
        geometry = gis_models.MultiPolygonField(srid=4326, spatial_index=True)
    else:
        # WKT storage fallback for local unit tests without PostGIS/GDAL
        geometry_wkt = models.TextField(default="")
    centroid_lat = models.FloatField(null=True, blank=True)
    centroid_lon = models.FloatField(null=True, blank=True)
    area_sq_km = models.FloatField(null=True, blank=True)
    min_lon = models.FloatField(null=True, blank=True, db_index=True)
    min_lat = models.FloatField(null=True, blank=True, db_index=True)
    max_lon = models.FloatField(null=True, blank=True, db_index=True)
    max_lat = models.FloatField(null=True, blank=True, db_index=True)
    properties = models.JSONField(default=dict, blank=True)

    class Meta:
        unique_together = [("dataset", "taz_id")]
        ordering = ["taz_id"]
        indexes = [
            models.Index(fields=["dataset", "taz_id"]),
            models.Index(fields=["dataset", "taz_name"]),
        ]

    def get_wkt(self) -> str:
        if settings.USE_POSTGIS:
            return self.geometry.wkt if self.geometry else ""
        return self.geometry_wkt

    def __str__(self):
        return f"{self.dataset.dataset_name} | TAZ {self.taz_id}: {self.taz_name}"
