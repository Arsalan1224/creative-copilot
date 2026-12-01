.PHONY: up down logs test lint seed smoke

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

smoke:
	docker compose run --rm api python -m scripts.smoke_test
