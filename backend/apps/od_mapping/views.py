import uuid
from pathlib import Path

from django.conf import settings
from django.http import HttpResponse
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import FormParser, JSONParser, MultiPartParser
from rest_framework.response import Response

from apps.taz.models import TAZDataset

from .exporter import export_csv_bytes, export_excel_bytes, export_weighted_csv_bytes
from .models import MappingResult, ODUpload
from .pipeline import inspect_od_file, process_od_upload
from .serializers import MappingResultSerializer, ODUploadSerializer
from .tasks import run_od_mapping_task


def _save_uploaded_file(uploaded_file) -> tuple[str, str]:
    media_dir = Path(settings.MEDIA_ROOT) / "od"
    media_dir.mkdir(parents=True, exist_ok=True)
    ext = uploaded_file.name.rsplit(".", 1)[-1].lower() if "." in uploaded_file.name else "csv"
    dest = media_dir / f"{uuid.uuid4()}.{ext}"
    with open(dest, "wb+") as out:
        for chunk in uploaded_file.chunks():
            out.write(chunk)
    return str(dest), ext


class ODUploadViewSet(viewsets.ModelViewSet):
    """Upload, preview, configure, run, inspect, and export OD-to-TAZ mapping jobs."""

    queryset = ODUpload.objects.all().select_related("dataset")
    serializer_class = ODUploadSerializer
    parser_classes = [MultiPartParser, FormParser, JSONParser]
    filterset_fields = ["dataset", "processing_status"]

    @action(detail=False, methods=["post"], url_path="upload")
    def upload_file(self, request):
        """Upload an Excel/CSV file, inspect columns & preview rows, and create an ODUpload record."""
        file_obj = request.FILES.get("file")
        dataset_id = request.data.get("dataset_id")
        if not file_obj:
            return Response({"error": "No OD file provided under key 'file'."}, status=status.HTTP_400_BAD_REQUEST)
        if not dataset_id:
            return Response({"error": "dataset_id is required."}, status=status.HTTP_400_BAD_REQUEST)

        dataset = TAZDataset.objects.filter(id=dataset_id).first()
        if not dataset:
            return Response({"error": "TAZ dataset not found."}, status=status.HTTP_404_NOT_FOUND)

        saved_path, ext = _save_uploaded_file(file_obj)
        if ext not in ("csv", "xlsx", "xls"):
            return Response({"error": "Supported formats: .csv, .xlsx, .xls"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            preview = inspect_od_file(saved_path, ext, sheet_name=request.data.get("sheet_name", ""))
        except Exception as exc:
            return Response({"error": f"Could not read uploaded file: {exc}"}, status=status.HTTP_400_BAD_REQUEST)

        origin_col = request.data.get("origin_column") or preview["guessed_origin_column"]
        dest_col = request.data.get("destination_column") or preview["guessed_destination_column"]

        upload = ODUpload.objects.create(
            dataset=dataset,
            filename=file_obj.name,
            file_path=saved_path,
            file_format=ext,
            sheet_name=preview["selected_sheet"],
            origin_column=origin_col,
            destination_column=dest_col,
            available_columns=preview["columns"],
            context_state=request.data.get("context_state") or dataset.default_state,
            context_city=request.data.get("context_city") or dataset.default_city,
            road_policy=request.data.get("road_policy") or settings.DEFAULT_ROAD_POLICY,
            locality_policy=request.data.get("locality_policy") or settings.DEFAULT_LOCALITY_POLICY,
            max_nearest_distance_m=float(request.data.get("max_nearest_distance_m") or settings.DEFAULT_MAX_NEAREST_DISTANCE_M),
            processing_status="uploaded",
        )

        data = ODUploadSerializer(upload).data
        data["preview"] = preview
        return Response(data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=["post"], url_path="run")
    def run_mapping(self, request, pk=None):
        """Update mapping configuration and trigger background Celery processing (or eager sync mode)."""
        upload = self.get_object()

        # Allow updating column/context/policy configuration prior to running
        for field in (
            "origin_column",
            "destination_column",
            "context_state",
            "context_city",
            "road_policy",
            "locality_policy",
        ):
            if field in request.data and request.data[field] is not None:
                setattr(upload, field, request.data[field])
        if "max_nearest_distance_m" in request.data and request.data["max_nearest_distance_m"] is not None:
            upload.max_nearest_distance_m = float(request.data["max_nearest_distance_m"])

        upload.processing_status = "queued"
        upload.current_stage = "Queued for background processing"
        upload.progress_percent = 1.0
        upload.save()

        use_sync = str(request.data.get("sync", "")).lower() in ("1", "true", "yes") or getattr(settings, "CELERY_TASK_ALWAYS_EAGER", False)
        if use_sync:
            process_od_upload(upload)
            upload.refresh_from_db()
            return Response(ODUploadSerializer(upload).data)

        try:
            task = run_od_mapping_task.delay(str(upload.id))
            upload.celery_task_id = task.id
            upload.save(update_fields=["celery_task_id"])
        except Exception as exc:
            # Graceful fallback if Redis broker is unreachable in local dev
            upload.error_message = f"Celery broker unavailable ({exc}); ran synchronously."
            process_od_upload(upload)
            upload.refresh_from_db()

        return Response(ODUploadSerializer(upload).data)

    @action(detail=True, methods=["get"], url_path="results")
    def results(self, request, pk=None):
        """Paginated, filterable MappingResult records for the dashboard table."""
        upload = self.get_object()
        qs = (
            MappingResult.objects.filter(upload=upload)
            .select_related("od_record", "origin_taz", "destination_taz")
            .order_by("od_record__row_index")
        )
        status_filter = request.query_params.get("status")
        if status_filter and status_filter != "all":
            qs = qs.filter(resolution_status=status_filter)

        search = (request.query_params.get("search") or "").strip()
        if search:
            from django.db.models import Q

            qs = qs.filter(
                Q(od_record__original_origin__icontains=search)
                | Q(od_record__original_destination__icontains=search)
                | Q(origin_taz__taz_name__icontains=search)
                | Q(destination_taz__taz_name__icontains=search)
                | Q(origin_taz__taz_id__icontains=search)
                | Q(destination_taz__taz_id__icontains=search)
            )

        page = self.paginate_queryset(qs)
        if page is not None:
            return self.get_paginated_response(MappingResultSerializer(page, many=True).data)
        return Response(MappingResultSerializer(qs, many=True).data)

    @action(detail=True, methods=["get"], url_path="map-points")
    def map_points(self, request, pk=None):
        """Return unique resolved origin/destination coordinates for interactive map overlay."""
        upload = self.get_object()
        qs = MappingResult.objects.filter(upload=upload).select_related("od_record", "origin_taz", "destination_taz")[:500]
        points = []
        seen = set()
        for mr in qs:
            for role, name, lat, lon, taz, conf, method, st in (
                ("origin", mr.od_record.original_origin, mr.origin_lat, mr.origin_lon, mr.origin_taz, mr.origin_confidence, mr.origin_mapping_method, mr.origin_status),
                ("destination", mr.od_record.original_destination, mr.destination_lat, mr.destination_lon, mr.destination_taz, mr.destination_confidence, mr.destination_mapping_method, mr.destination_status),
            ):
                if lat is None or lon is None:
                    continue
                key = (round(lat, 5), round(lon, 5), role)
                if key in seen:
                    continue
                seen.add(key)
                points.append({
                    "role": role,
                    "label": name,
                    "lat": lat,
                    "lon": lon,
                    "taz_id": taz.taz_id if taz else None,
                    "taz_name": taz.taz_name if taz else None,
                    "confidence": round(conf, 3),
                    "method": method,
                    "status": st,
                })
        return Response({"points": points})

    @action(detail=True, methods=["get"], url_path="export")
    def export(self, request, pk=None):
        """Download original OD file enriched with TAZ IDs, coordinates, confidence, and method."""
        upload = self.get_object()
        fmt = (request.query_params.get("file_format") or request.query_params.get("format") or "xlsx").lower()
        stem = upload.filename.rsplit(".", 1)[0]

        if fmt == "csv":
            data = export_csv_bytes(upload)
            resp = HttpResponse(data, content_type="text/csv; charset=utf-8")
            resp["Content-Disposition"] = f'attachment; filename="{stem}_mapped.csv"'
            return resp

        if fmt == "weighted_csv":
            data = export_weighted_csv_bytes(upload)
            resp = HttpResponse(data, content_type="text/csv; charset=utf-8")
            resp["Content-Disposition"] = f'attachment; filename="{stem}_weighted_taz.csv"'
            return resp

        data = export_excel_bytes(upload, include_weighted_sheet=True)
        resp = HttpResponse(
            data,
            content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        )
        resp["Content-Disposition"] = f'attachment; filename="{stem}_mapped.xlsx"'
        return resp
