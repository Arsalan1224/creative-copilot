# Creative Copilot

A chat assistant for marketing teams that answers questions from ad performance data and uploaded documents.

> Work in progress: project setup is done; features follow.

## Run it

Requires Docker Desktop (with WSL2 on Windows). Nothing else is installed on your machine.

1. Copy `.env.example` to `.env` and fill in `GEMINI_API_KEY` (the Langfuse keys are optional)
2. Run `docker compose up --build`
3. Open http://localhost:3000. The API is at http://localhost:8000 (docs at `/docs`, status at `/health`)

## Checks

| What | Command |
| --- | --- |
| Tests | `docker compose run --rm --no-deps api pytest -p no:cacheprovider` |
| Lint | `docker compose run --rm --no-deps api ruff check --no-cache .` |
| API keys work | `docker compose run --rm api python -m scripts.smoke_test` |
