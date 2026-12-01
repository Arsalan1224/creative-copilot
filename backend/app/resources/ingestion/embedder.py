"""Embeds chunks in batches, waiting when the provider asks us to slow down."""

import time
from collections.abc import Callable, Sequence

from app.config import get_settings
from app.resources.ingestion.errors import (
    IngestionError,
    TimeLimitReached,
    TransientIngestionError,
)
from app.utils.langfuse_client import describe, embedding_usage, observe
from app.utils.llm import MissingSettingError, get_embeddings
from app.utils.llm_errors import LLMProblem, classify
from app.utils.llm_pricing import estimate_tokens

BATCH_SIZE = 20
# Waiting inside the job keeps the batches already done; a retried job starts over.
WAITS_S = (5, 15, 30, 60)

_PERMANENT = {
    LLMProblem.DAILY_QUOTA: "The free daily limit of the embedding service is used up. "
    "Upload the file again tomorrow.",
    LLMProblem.REJECTED: "The embedding service refused the request. Check GEMINI_API_KEY and "
    "EMBEDDING_MODEL in the settings.",
}


def embed_texts(
    texts: Sequence[str], deadline: float, on_progress: Callable[[int], None] = lambda _: None
) -> list[list[float]]:
    """`deadline` is a time.monotonic() value after which it gives up."""
    try:
        embeddings = get_embeddings()
    except MissingSettingError as error:
        raise IngestionError(f"Documents can't be processed yet. {error}.") from error

    vectors: list[list[float]] = []
    for start in range(0, len(texts), BATCH_SIZE):
        on_progress(len(vectors))
        batch = list(texts[start : start + BATCH_SIZE])
        with observe("embed_chunks", as_type="embedding", input=batch) as step:
            result = _embed_batch(embeddings, batch, deadline, step)
            _check(result, len(batch))
            step.update(
                **embedding_usage(get_settings().embedding_model, estimate_tokens(batch)),
                output={"vectors": len(result), "dimensions": get_settings().embedding_dim},
            )
        vectors += result
    return vectors


def _embed_batch(embeddings, batch: list[str], deadline: float, step) -> list[list[float]]:
    for wait_s in (*WAITS_S, None):
        try:
            return embeddings.embed_documents(batch)
        except TimeLimitReached:
            raise
        except Exception as error:
            problem = classify(error)
            if problem in _PERMANENT:
                raise IngestionError(_PERMANENT[problem]) from error
            if wait_s is None or time.monotonic() + wait_s > deadline:
                raise TransientIngestionError(
                    "The embedding service is too busy. Upload the file again in a few minutes."
                ) from error
            step.update(level="WARNING", status_message=f"Waited {wait_s} s: {describe(error)}")
            time.sleep(wait_s)
    raise AssertionError("unreachable")


def _check(vectors: list[list[float]], expected: int) -> None:
    size = get_settings().embedding_dim
    if len(vectors) != expected or any(len(vector) != size for vector in vectors):
        raise IngestionError(
            f"The embedding model returned vectors of the wrong size. EMBEDDING_DIM is {size}."
        )
