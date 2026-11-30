"""Worker entrypoint on Vercel (see [tool.vercel] in pyproject.toml).

Vercel calls this module when the queue has a task. Docker runs a normal worker instead.
"""

from app.worker import tasks  # noqa: F401  (registers the tasks)
from app.worker.celery_worker import celery_app as app

__all__ = ["app"]
