from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.main import create_app


def make_client(db_error=None, redis_error=None) -> TestClient:
    app = create_app()  # used without its lifespan, so no real connections are opened
    connection = AsyncMock()
    connection.execute.side_effect = db_error
    context = MagicMock()
    context.__aenter__ = AsyncMock(return_value=connection)
    context.__aexit__ = AsyncMock(return_value=False)
    app.state.pool = MagicMock()
    app.state.pool.connection.return_value = context
    app.state.redis = MagicMock(ping=AsyncMock(side_effect=redis_error))
    return TestClient(app)


def test_all_healthy():
    response = make_client().get("/health")
    assert response.status_code == 200
    assert response.json() == {"db": "ok", "redis": "ok"}


@pytest.mark.parametrize(
    ("errors", "expected"),
    [
        ({"db_error": OSError("secret-host")}, {"db": "error", "redis": "ok"}),
        ({"redis_error": OSError("secret-host")}, {"db": "ok", "redis": "error"}),
    ],
)
def test_a_failure_returns_503_without_leaking_details(errors, expected):
    response = make_client(**errors).get("/health")
    assert response.status_code == 503
    assert response.json() == expected
