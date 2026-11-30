from app.worker.celery_worker import celery_app


@celery_app.task(name="ping")
def ping() -> str:
    return "pong"
