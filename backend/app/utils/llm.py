"""Builds chat and embedding models from settings. Nothing else names a provider."""

from google.genai import Client
from google.genai.types import HttpOptions, HttpRetryOptions
from langchain_core.embeddings import Embeddings
from langchain_core.language_models import BaseChatModel
from langchain_google_genai import ChatGoogleGenerativeAI, GoogleGenerativeAIEmbeddings
from langchain_openai import ChatOpenAI

from app.config import Settings, get_settings

TIMEOUT_S = 60
EMBEDDING_TIMEOUT_S = 30
MAX_RETRIES = 2  # after the first try


class MissingSettingError(RuntimeError):
    pass


def get_chat_model(*, model: str | None = None, thinking: bool = False) -> BaseChatModel:
    """Chat model of the selected provider. `thinking` has an effect on Gemini only."""
    settings = get_settings()
    if settings.llm_provider == "gemini":
        return _gemini(settings, model, thinking)
    return _openai_compatible(settings, model)


def _gemini(settings: Settings, model: str | None, thinking: bool) -> BaseChatModel:
    _require(settings, "gemini_api_key")
    thinking_config = (
        {"include_thoughts": True, "thinking_level": settings.thinking_level} if thinking else None
    )
    return ChatGoogleGenerativeAI(
        model=model or settings.chat_model,
        api_key=settings.gemini_api_key,
        thinking_config=thinking_config,
        timeout=TIMEOUT_S,
        max_retries=MAX_RETRIES + 1,  # Gemini counts the first try too
    )


def _openai_compatible(settings: Settings, model: str | None) -> BaseChatModel:
    _require(
        settings,
        "openai_compatible_base_url",
        "openai_compatible_api_key",
        "openai_compatible_chat_model",
    )
    return ChatOpenAI(
        model=model or settings.chat_model,
        api_key=settings.openai_compatible_api_key,
        base_url=settings.openai_compatible_base_url,
        timeout=TIMEOUT_S,
        max_retries=MAX_RETRIES,
        stream_usage=True,  # token counts are off by default for custom base URLs
    )


def get_embeddings() -> Embeddings:
    settings = get_settings()
    _require(settings, "gemini_api_key")
    embeddings = GoogleGenerativeAIEmbeddings(
        model=settings.embedding_model,
        api_key=settings.gemini_api_key,
        output_dimensionality=settings.embedding_dim,
    )
    # The library has no working timeout setting, so a hung service would block for ever.
    embeddings.client = Client(
        api_key=settings.gemini_api_key.get_secret_value(),
        http_options=HttpOptions(timeout=EMBEDDING_TIMEOUT_S * 1000),
    )
    return embeddings


def get_gemini_client(timeout_s: int) -> Client:
    """For what LangChain has no class for: files and videos. It never retries by itself."""
    settings = get_settings()
    _require(settings, "gemini_api_key")
    return Client(
        api_key=settings.gemini_api_key.get_secret_value(),
        http_options=HttpOptions(
            timeout=timeout_s * 1000, retry_options=HttpRetryOptions(attempts=1)
        ),
    )


def _require(settings: Settings, *names: str) -> None:
    missing = [name.upper() for name in names if not getattr(settings, name)]
    if missing:
        raise MissingSettingError(f"Not set in .env: {', '.join(missing)}")
