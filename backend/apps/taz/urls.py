from django.urls import include, path
from rest_framework.routers import DefaultRouter
from .views import TAZDatasetViewSet

router = DefaultRouter()
router.register(r"datasets", TAZDatasetViewSet, basename="taz-dataset")

urlpatterns = [
    path("", include(router.urls)),
]
