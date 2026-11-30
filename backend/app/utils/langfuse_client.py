"""Optional Langfuse tracing: without keys it is off and the app still runs."""

import logging
from functools import lru_cache

from langfuse import Langfuse

from app.config import get_settings

logger = logging.getLogger(__name__)


@lru_cache
def get_langfuse() -> Langfuse | None:
    """Cached, so the warning is logged once per process."""
    settings = get_settings()
    if not settings.tracing_enabled:
        logger.warning("Langfuse keys are not set: tracing is off")
        return None
    return Langfuse(
        public_key=settings.langfuse_public_key,
        secret_key=settings.langfuse_secret_key.get_secret_value(),
        base_url=settings.langfuse_base_url,
        environment=settings.app_env,
    )
