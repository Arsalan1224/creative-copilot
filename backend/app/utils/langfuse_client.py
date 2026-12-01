"""Optional Langfuse tracing: without keys it is off and the app still runs.

Sending happens in a background thread, so a slow or unreachable Langfuse delays nothing.
"""

import asyncio
import logging
from collections.abc import Iterator
from contextlib import contextmanager, nullcontext
from functools import lru_cache
from typing import Any

from langfuse import Langfuse, propagate_attributes
from opentelemetry import trace

from app.config import get_settings
from app.utils.llm_pricing import embedding_cost

logger = logging.getLogger(__name__)
MAX_CAUSES = 4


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
        release=settings.vercel_git_commit_sha,
    )


class _Off:
    def update(self, **_: Any) -> None:
        pass


@contextmanager
def observe(
    name: str,
    *,
    as_type: str = "span",
    trace_id: str | None = None,
    session_id: str | None = None,
    user_id: str | None = None,
    tags: list[str] | None = None,
    **attributes: Any,
) -> Iterator[Any]:
    """One step of a trace. Steps opened inside it become its children.

    An error that leaves it is recorded with its causes. `session_id`, `user_id` and `tags` are
    for the outermost step, and hold for everything inside it.
    """
    client = get_langfuse()
    if client is None:
        yield _Off()
        return
    # Inside another trace (the evaluation's) this is a part of that one.
    context = {"trace_id": trace_id} if trace_id and not current_trace_id() else None
    shared = {"session_id": session_id, "user_id": user_id, "tags": tags}
    shared = {key: value for key, value in shared.items() if value}
    with (
        propagate_attributes(**shared, trace_name=name) if shared else nullcontext(),
        client.start_as_current_observation(
            name=name, as_type=as_type, trace_context=context, **attributes
        ) as observation,
    ):
        try:
            yield observation
        except (asyncio.CancelledError, GeneratorExit):
            observation.update(level="WARNING", status_message="Stopped before it was finished")
            raise
        except BaseException as error:
            observation.update(level="ERROR", status_message=describe(error))
            raise


def current_trace_id() -> str | None:
    # Not Langfuse's own function: that one logs a warning if there is none.
    current = trace.get_current_span().get_span_context()
    return trace.format_trace_id(current.trace_id) if current.is_valid else None


def embedding_usage(model: str, tokens: int) -> dict[str, Any]:
    """Attributes of an embedding step.

    The cost is sent along, so no price has to be set up in the Langfuse project.
    """
    cost = embedding_cost(model, tokens)
    return {
        "model": model,
        "usage_details": {"input": tokens},
        "cost_details": {"input": float(cost)} if cost is not None else None,
        "metadata": {"tokens": "estimated, the API does not report them"},
    }


def describe(error: BaseException) -> str:
    """The error and what caused it, for whoever reads the trace."""
    parts: list[str] = []
    current: BaseException | None = error
    while current is not None and len(parts) < MAX_CAUSES:
        parts.append(f"{type(current).__name__}: {current}".removesuffix(": ")[:500])
        current = current.__cause__ or current.__context__
    return " <- ".join(parts)


def flush() -> None:
    """Sends what is waiting. For code that may be stopped right after its work."""
    client = get_langfuse()
    if client is None:
        return
    try:
        client.flush()
    except Exception:  # tracing must never break the work
        logger.warning("Traces could not be sent", exc_info=True)
