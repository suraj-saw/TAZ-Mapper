from django.urls import include, path
from rest_framework.routers import DefaultRouter
from .views import GeocodingCacheViewSet, LocationEntityViewSet

router = DefaultRouter()
router.register(r"entities", LocationEntityViewSet, basename="location-entity")
router.register(r"cache", GeocodingCacheViewSet, basename="geocoding-cache")

urlpatterns = [
    path("", include(router.urls)),
]
