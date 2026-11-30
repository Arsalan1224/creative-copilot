import pytest

from app.config import Settings
from app.utils import langfuse_client


@pytest.mark.parametrize("scheme", ["postgres", "postgresql"])
def test_database_urls_are_normalised(scheme):
    settings = Settings(database_url=f"{scheme}://u:p@h:5432/d?sslmode=require")
    assert settings.psycopg_url == "postgresql://u:p@h:5432/d?sslmode=require"
    assert settings.sqlalchemy_url == "postgresql+psycopg://u:p@h:5432/d?sslmode=require"


def test_blank_variables_use_defaults(monkeypatch):
    monkeypatch.setenv("GEMINI_CHAT_MODEL", "")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    settings = Settings()
    assert settings.gemini_chat_model
    assert settings.gemini_api_key is None


def test_cors_origins_are_split_and_trimmed():
    settings = Settings(cors_origins="http://a.test/, https://b.test")
    assert settings.cors_origin_list == ["http://a.test", "https://b.test"]


def test_secrets_are_hidden_when_printed():
    assert "top-secret" not in repr(Settings(gemini_api_key="top-secret"))


def test_tracing_is_off_without_keys_and_warns_once(monkeypatch, caplog):
    settings = Settings(langfuse_public_key=None, langfuse_secret_key=None)
    monkeypatch.setattr(langfuse_client, "get_settings", lambda: settings)
    langfuse_client.get_langfuse.cache_clear()
    try:
        assert langfuse_client.get_langfuse() is None
        assert langfuse_client.get_langfuse() is None
    finally:
        langfuse_client.get_langfuse.cache_clear()
    assert caplog.text.count("tracing is off") == 1


def test_queue_defaults_to_redis_and_can_be_hosted():
    local = Settings(celery_broker_url=None, celery_result_backend=None, redis_url="redis://r:1/0")
    assert (local.broker_url, local.result_backend_url) == ("redis://r:1/0", "redis://r:1/0")
    assert local.uses_redis

    hosted = Settings(
        celery_broker_url="vercel://", celery_result_backend="vercel-runtime-cache://"
    )
    assert (hosted.broker_url, hosted.result_backend_url) == (
        "vercel://",
        "vercel-runtime-cache://",
    )
    assert not hosted.uses_redis
