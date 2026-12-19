from django.contrib import admin
from .models import MappingResult, ODRecord, ODUpload

admin.site.register(ODUpload)
admin.site.register(ODRecord)
admin.site.register(MappingResult)
