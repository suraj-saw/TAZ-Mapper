from rest_framework import serializers
from .models import GeocodingCache, LocationAlias, LocationEntity


class LocationAliasSerializer(serializers.ModelSerializer):
    class Meta:
        model = LocationAlias
        fields = ["id", "alias", "language", "source"]


class LocationEntitySerializer(serializers.ModelSerializer):
    aliases = LocationAliasSerializer(many=True, read_only=True)

    class Meta:
        model = LocationEntity
        fields = [
            "id",
            "normalized_name",
            "display_name",
            "entity_type",
            "latitude",
            "longitude",
            "locality",
            "city",
            "district",
            "state",
            "pincode",
            "source",
            "source_identifier",
            "license",
            "importance",
            "aliases",
        ]


class GeocodingCacheSerializer(serializers.ModelSerializer):
    class Meta:
        model = GeocodingCache
        fields = [
            "id",
            "normalized_query",
            "raw_example",
            "extracted_entities",
            "selected_candidate",
            "resolution_status",
            "confidence",
            "source",
            "hit_count",
            "updated_at",
        ]
