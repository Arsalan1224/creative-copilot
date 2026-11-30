#!/bin/sh
exec celery -A app.worker.celery_worker:celery_app worker --loglevel=INFO --concurrency="${WORKER_CONCURRENCY:-2}"
