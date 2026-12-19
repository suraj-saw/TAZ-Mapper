from django.db import models


class LocationEntity(models.Model):
    """Canonical Indian geographical reference entity from OSM, GeoNames, or India PIN Directory."""

    ENTITY_TYPES = [
        ("road", "Road / Street"),
        ("railway_station", "Railway Station"),
        ("mall", "Shopping Mall"),
        ("hospital", "Hospital / Clinic"),
        ("airport", "Airport"),
        ("bus_stand", "Bus Stand / Terminal"),
        ("landmark", "Landmark / POI"),
        ("locality", "Locality / Neighbourhood"),
        ("city", "City / Town"),
        ("district", "District"),
        ("state", "State / UT"),
        ("pincode", "PIN Code / Post Office"),
        ("unknown", "Unknown"),
    ]

    SOURCE_CHOICES = [
        ("osm", "OpenStreetMap"),
        ("geonames", "GeoNames"),
        ("india_pincode", "India PIN Code Directory"),
        ("pelias", "Pelias"),
        ("manual", "Manual / Curated"),
    ]

    id = models.BigAutoField(primary_key=True)
    normalized_name = models.CharField(max_length=255, db_index=True)
    display_name = models.CharField(max_length=255)
    entity_type = models.CharField(max_length=32, choices=ENTITY_TYPES, default="unknown", db_index=True)
    latitude = models.FloatField(db_index=True)
    longitude = models.FloatField(db_index=True)
    # Optional richer geometry (LineString for roads, Polygon for localities) in WKT EPSG:4326
    geometry_wkt = models.TextField(blank=True, default="")
    locality = models.CharField(max_length=150, blank=True, default="")
    city = models.CharField(max_length=150, blank=True, default="", db_index=True)
    district = models.CharField(max_length=150, blank=True, default="", db_index=True)
    state = models.CharField(max_length=150, blank=True, default="", db_index=True)
    pincode = models.CharField(max_length=10, blank=True, default="", db_index=True)
    country_code = models.CharField(max_length=4, default="IN")
    source = models.CharField(max_length=32, choices=SOURCE_CHOICES, db_index=True)
    source_identifier = models.CharField(max_length=128, db_index=True)
    license = models.CharField(max_length=128, blank=True, default="")
    importance = models.FloatField(default=0.5)
    metadata = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = [("source", "source_identifier")]
        indexes = [
            models.Index(fields=["normalized_name", "city"]),
            models.Index(fields=["normalized_name", "state"]),
            models.Index(fields=["latitude", "longitude"]),
            models.Index(fields=["entity_type", "city"]),
        ]

    def __str__(self):
        return f"{self.display_name} ({self.entity_type}, {self.city or self.state})"


class LocationAlias(models.Model):
    """Alternative, vernacular, transliterated, or abbreviated names for a LocationEntity."""

    id = models.BigAutoField(primary_key=True)
    location_entity = models.ForeignKey(LocationEntity, on_delete=models.CASCADE, related_name="aliases")
    alias = models.CharField(max_length=255)
    normalized_alias = models.CharField(max_length=255, db_index=True)
    language = models.CharField(max_length=16, blank=True, default="en")
    source = models.CharField(max_length=32, blank=True, default="osm")

    class Meta:
        indexes = [
            models.Index(fields=["normalized_alias"]),
            models.Index(fields=["location_entity", "language"]),
        ]

    def __str__(self):
        return f"{self.alias} -> {self.location_entity.display_name}"


class GeocodingCache(models.Model):
    """Persistent cache of unique normalized location queries and their ranked candidates."""

    STATUS_CHOICES = [
        ("resolved", "Resolved"),
        ("ambiguous", "Ambiguous"),
        ("unmatched", "Unmatched"),
        ("error", "Error"),
    ]

    id = models.BigAutoField(primary_key=True)
    normalized_query = models.CharField(max_length=512, db_index=True)
    context_hash = models.CharField(max_length=64, db_index=True)
    raw_example = models.CharField(max_length=512, blank=True, default="")
    extracted_entities = models.JSONField(default=dict, blank=True)
    candidate_results = models.JSONField(default=list, blank=True)
    selected_candidate = models.JSONField(default=dict, blank=True, null=True)
    resolution_status = models.CharField(max_length=32, choices=STATUS_CHOICES, default="unmatched", db_index=True)
    confidence = models.FloatField(default=0.0)
    source = models.CharField(max_length=64, blank=True, default="")
    hit_count = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = [("normalized_query", "context_hash")]
        indexes = [
            models.Index(fields=["normalized_query", "context_hash"]),
            models.Index(fields=["resolution_status"]),
        ]

    def __str__(self):
        return f"{self.normalized_query} [{self.resolution_status} {self.confidence:.2f}]"
