from unittest.mock import AsyncMock, MagicMock

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from app.resources.health import services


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


def test_redis_is_not_checked_when_a_hosted_queue_is_used():
    client = make_client()
    client.app.state.redis = None
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"db": "ok"}


@pytest.mark.parametrize(
    ("answer", "code", "expected"), [("pong", 200, "ok"), ("wrong", 503, "error")]
)
def test_worker_check_runs_a_real_task(monkeypatch, answer, code, expected):
    task = MagicMock(result=answer)
    task.ready.side_effect = [False, True]
    monkeypatch.setattr(services, "ping", MagicMock(delay=MagicMock(return_value=task)))
    response = make_client().post("/health/worker")
    assert response.status_code == code
    assert response.json() == {"worker": expected}


def test_worker_check_gives_up_after_the_timeout(monkeypatch):
    task = MagicMock(ready=MagicMock(return_value=False))
    monkeypatch.setattr(services, "ping", MagicMock(delay=MagicMock(return_value=task)))
    monkeypatch.setattr(services, "WORKER_TIMEOUT_S", 0.1)
    assert make_client().post("/health/worker").status_code == 503


@pytest.mark.parametrize(("vercel", "code"), [(True, 404), (False, 200)])
def test_the_api_description_is_not_public(monkeypatch, vercel, code):
    monkeypatch.setattr("app.main.get_settings", lambda: Settings(vercel=vercel))
    client = TestClient(create_app())
    for path in ("/docs", "/redoc", "/openapi.json"):
        assert client.get(path).status_code == code


def test_the_worker_check_is_not_public(monkeypatch):
    monkeypatch.setattr("app.main.get_settings", lambda: Settings(vercel=True))
    assert TestClient(create_app()).post("/health/worker").status_code == 404
