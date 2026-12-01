import socket
import time

import pytest
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI

from app.config import Settings
from app.utils import llm

BOTH = {
    "gemini_api_key": "g-key",
    "gemini_chat_model": "gemini-test",
    "openai_compatible_base_url": "http://llm.test/v1",
    "openai_compatible_api_key": "o-key",
    "openai_compatible_chat_model": "qwen-test",
}


@pytest.fixture
def use(monkeypatch):
    def _use(**values):
        settings = Settings(**values)
        monkeypatch.setattr(llm, "get_settings", lambda: settings)
        return settings

    return _use


def test_one_setting_switches_between_configured_providers(use):
    use(llm_provider="gemini", **BOTH)
    assert isinstance(llm.get_chat_model(), ChatGoogleGenerativeAI)

    use(llm_provider="openai_compatible", **BOTH)
    model = llm.get_chat_model()
    assert isinstance(model, ChatOpenAI)
    assert model.model_name == "qwen-test"


def test_judge_falls_back_to_the_chat_model(use):
    settings = use(llm_provider="openai_compatible", **BOTH, openai_compatible_judge_model=None)
    assert settings.judge_model == "qwen-test"


def test_missing_settings_are_named(use):
    use(
        llm_provider="openai_compatible",
        openai_compatible_base_url=None,
        openai_compatible_api_key=None,
        openai_compatible_chat_model="qwen-test",
    )
    with pytest.raises(llm.MissingSettingError) as error:
        llm.get_chat_model()
    assert "OPENAI_COMPATIBLE_BASE_URL, OPENAI_COMPATIBLE_API_KEY" in str(error.value)


def test_embeddings_need_the_gemini_key_whichever_llm_answers(use):
    use(**BOTH | {"llm_provider": "openai_compatible", "gemini_api_key": None})
    with pytest.raises(llm.MissingSettingError, match="GEMINI_API_KEY"):
        llm.get_embeddings()


def test_a_hung_embedding_service_is_given_up_on(use, monkeypatch):
    use(**BOTH)
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen()  # accepts connections and never answers
        url = f"http://127.0.0.1:{server.getsockname()[1]}"
        monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", url)
        monkeypatch.setattr(llm, "EMBEDDING_TIMEOUT_S", 1)
        started = time.monotonic()
        with pytest.raises(Exception, match="timed out|Timeout"):
            llm.get_embeddings().embed_documents(["text"])
        assert time.monotonic() - started < 10
