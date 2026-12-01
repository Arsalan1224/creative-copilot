from uuid import UUID

from celery import Task

from app.resources.ingestion.errors import TransientIngestionError
from app.resources.ingestion.pipeline import process_document
from app.utils.langfuse_client import flush
from app.worker.celery_worker import celery_app

SOFT_TIME_LIMIT_S = 250


@celery_app.task(name="ping")
def ping() -> str:
    return "pong"


@celery_app.task(
    name="ingest_document",
    bind=True,
    ignore_result=True,
    max_retries=None,  # the document's attempts are counted in Postgres
    soft_time_limit=SOFT_TIME_LIMIT_S,
)
def ingest_document(self: Task, document_id: str) -> None:
    try:
        process_document(UUID(document_id))
    except TransientIngestionError as error:
        raise self.retry(exc=error, countdown=20 * 2**self.request.retries) from error
    finally:
        flush()  # the process may be stopped right after the task


def enqueue_document(document_id: UUID) -> None:
    """Raises quickly if the queue can't be reached, instead of retrying for a long time."""
    ingest_document.apply_async((str(document_id),), retry=False)
