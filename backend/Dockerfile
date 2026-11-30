FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS base
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
WORKDIR /app
RUN useradd --create-home app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev

# Local image: adds pytest and ruff. docker-compose.yml builds this target.
FROM base AS dev
RUN uv sync --frozen
COPY . .
USER app
CMD ["sh", "app/utils/scripts/startup.sh"]

# Deployed image: last stage, so it is the default target (used by Render).
FROM base AS prod
COPY . .
USER app
CMD ["sh", "app/utils/scripts/startup.render.sh"]
