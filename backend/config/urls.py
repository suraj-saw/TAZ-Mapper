from django.contrib import admin
from django.http import JsonResponse
from django.urls import include, path


def health_check(request):
    from django.conf import settings
    from apps.gazetteer.pelias_client import PeliasClient

    pelias_status = PeliasClient().health_check() if settings.PELIAS_ENABLED else {"available": False, "reason": "disabled"}
    return JsonResponse({
        "status": "ok",
        "service": "taz-mapper-backend",
        "postgis_enabled": settings.USE_POSTGIS,
        "pelias": pelias_status,
    })


urlpatterns = [
    path("admin/", admin.site.urls),
    path("api/health/", health_check, name="health-check"),
    path("api/taz/", include("apps.taz.urls")),
    path("api/gazetteer/", include("apps.gazetteer.urls")),
    path("api/od/", include("apps.od_mapping.urls")),
]
