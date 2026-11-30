from celery import Celery
from celery.signals import worker_ready

from app.config import get_settings
from app.utils.langfuse_client import get_langfuse

_redis_url = get_settings().redis_url

celery_app = Celery(
    "creative_copilot", broker=_redis_url, backend=_redis_url, include=["app.worker.tasks"]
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


@worker_ready.connect
def _on_ready(**_) -> None:
    get_langfuse()  # logs the "tracing is off" warning when keys are missing
