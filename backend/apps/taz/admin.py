from django.contrib import admin
from .models import TAZBoundary, TAZDataset

admin.site.register(TAZDataset)
admin.site.register(TAZBoundary)
