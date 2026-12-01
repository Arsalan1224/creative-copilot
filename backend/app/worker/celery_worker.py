import logging

from celery import Celery
from celery.signals import worker_ready

from app.config import get_settings
from app.resources.ingestion import jobs
from app.utils.langfuse_client import get_langfuse

logger = logging.getLogger(__name__)
_settings = get_settings()

celery_app = Celery(
    "creative_copilot",
    broker=_settings.broker_url,
    backend=_settings.result_backend_url,
    include=["app.worker.tasks"],
)
celery_app.conf.update(
    # A task is acknowledged only after it finishes, so a crash re-delivers it.
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_time_limit=300,
    result_expires=3600,
    broker_connection_retry_on_startup=True,
    timezone="UTC",
)
if _settings.uses_redis:
    # A message whose worker disappeared is delivered again after this time, not after an hour.
    celery_app.conf.broker_transport_options = {"visibility_timeout": 900}
else:
    # Hosted queue: keep a message hidden while its task may still be running.
    celery_app.conf.broker_transport_options = {"lease_duration": 300}


@worker_ready.connect
def _on_ready(**_) -> None:
    # Only for the "tracing is off" warning. With keys, every child process makes its own
    # client: the threads that send traces do not survive a fork.
    if not _settings.tracing_enabled:
        get_langfuse()
    from app.worker.tasks import enqueue_document

    try:
        jobs.recover_unfinished(enqueue_document, queued_stale_s=10)
    except Exception:  # the worker must start anyway; a status check recovers later
        logger.exception("Recovery of stuck documents failed")
