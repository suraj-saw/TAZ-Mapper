import logging
from celery import shared_task
from .models import ODUpload
from .pipeline import process_od_upload

logger = logging.getLogger(__name__)


@shared_task(bind=True, max_retries=2, default_retry_delay=10)
def run_od_mapping_task(self, upload_id: str) -> dict:
    """Background Celery task to process an uploaded OD Excel/CSV job."""
    try:
        upload = ODUpload.objects.select_related("dataset").get(id=upload_id)
        process_od_upload(upload)
        return {
            "upload_id": str(upload.id),
            "status": upload.processing_status,
            "total_rows": upload.total_rows,
            "unique_locations": upload.unique_locations,
            "mapped_records": upload.mapped_records,
        }
    except ODUpload.DoesNotExist:
        logger.error("ODUpload %s not found.", upload_id)
        return {"upload_id": upload_id, "status": "missing"}
    except Exception as exc:
        logger.exception("Error in run_od_mapping_task for %s", upload_id)
        raise exc
