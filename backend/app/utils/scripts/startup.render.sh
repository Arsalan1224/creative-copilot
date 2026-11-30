#!/bin/sh
# Render's free tier has one container: run migrations, the worker and the API.
# If either process dies, exit so Render restarts the container.
set -e
sh app/utils/scripts/migrate.sh

celery -A app.worker.celery_worker:celery_app worker --loglevel=INFO --concurrency=1 &
worker=$!
sh app/utils/scripts/startup.sh &
api=$!

trap 'kill -TERM "$worker" "$api" 2>/dev/null' TERM INT

while kill -0 "$worker" 2>/dev/null && kill -0 "$api" 2>/dev/null; do
    sleep 5 &
    wait $! || true
done

kill -TERM "$worker" "$api" 2>/dev/null || true
wait
exit 1
