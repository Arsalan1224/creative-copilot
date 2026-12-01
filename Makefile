.PHONY: up down logs test lint seed sample-docs smoke eval

up:
	docker compose up --build

down:
	docker compose down

logs:
	docker compose logs -f

test:
	docker compose run --rm api pytest -p no:cacheprovider

lint:
	docker compose run --rm --no-deps api ruff check --no-cache .

seed:
	docker compose run --rm api python -m scripts.seed_ads --reset

sample-docs:
	docker compose run --rm --no-deps --user root -v ./sample_data:/sample_data api python -m scripts.make_sample_docs

smoke:
	docker compose run --rm api python -m scripts.smoke_test

eval:
	docker compose run --rm api python -m app.resources.evaluation.runner
