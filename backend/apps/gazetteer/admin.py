from django.contrib import admin
from .models import GeocodingCache, LocationAlias, LocationEntity

admin.site.register(LocationEntity)
admin.site.register(LocationAlias)
admin.site.register(GeocodingCache)
