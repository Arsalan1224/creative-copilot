FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim
ENV UV_PROJECT_ENVIRONMENT=/opt/venv \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1
WORKDIR /app
RUN useradd --create-home app
COPY pyproject.toml uv.lock ./
# Includes pytest and ruff, so tests and lint run in the same image.
RUN uv sync --frozen
COPY . .
USER app
CMD ["sh", "app/utils/scripts/startup.sh"]
