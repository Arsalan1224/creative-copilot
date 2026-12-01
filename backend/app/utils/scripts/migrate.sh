#!/bin/sh
set -e
alembic upgrade head
python -m scripts.check_embedding_dim
python -m scripts.seed_ads
