from django.db.models import Count, Sum
from rest_framework import viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from apps.geo_engine.resolver import LocationResolver
from apps.taz.models import TAZDataset

from .models import GeocodingCache, LocationEntity
from .serializers import GeocodingCacheSerializer, LocationEntitySerializer


class LocationEntityViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = LocationEntity.objects.all().prefetch_related("aliases")
    serializer_class = LocationEntitySerializer
    filterset_fields = ["entity_type", "source", "city", "state", "pincode"]
    search_fields = ["display_name", "normalized_name", "city", "district", "state", "pincode"]

    @action(detail=False, methods=["get"], url_path="stats")
    def stats(self, request):
        by_source = list(LocationEntity.objects.values("source").annotate(count=Count("id")))
        by_type = list(LocationEntity.objects.values("entity_type").annotate(count=Count("id")))
        cache_stats = GeocodingCache.objects.aggregate(
            total_entries=Count("id"),
            total_hits=Sum("hit_count"),
        )
        return Response({
            "total_entities": LocationEntity.objects.count(),
            "by_source": by_source,
            "by_type": by_type,
            "cache": cache_stats,
        })

    @action(detail=False, methods=["post"], url_path="resolve-test")
    def resolve_test(self, request):
        """Interactive diagnostic endpoint to inspect NLP extraction & candidate ranking for any query."""
        query = str(request.data.get("query") or "").strip()
        if not query:
            return Response({"error": "Provide a non-empty 'query' field."}, status=400)

        dataset_id = request.data.get("dataset_id")
        dataset = TAZDataset.objects.filter(id=dataset_id).first() if dataset_id else None
        state = request.data.get("state") or None
        city = request.data.get("city") or None

        resolver = LocationResolver(dataset=dataset, context_state=state, context_city=city, use_cache=False)
        result, _ = resolver.resolve_one(query)
        return Response(result)


class GeocodingCacheViewSet(viewsets.ReadOnlyModelViewSet):
    queryset = GeocodingCache.objects.all().order_by("-hit_count", "-updated_at")
    serializer_class = GeocodingCacheSerializer
    filterset_fields = ["resolution_status", "source"]
    search_fields = ["normalized_query", "raw_example"]
