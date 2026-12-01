"""Finds passages by meaning and by keyword, and drops those that are not about the question."""

from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.resources.ingestion.extractor import PDF
from app.resources.retrieval.schemas import Passage, SearchResult
from app.utils.errors import AppError
from app.utils.llm import MissingSettingError, get_embeddings
from app.utils.llm_errors import LLMProblem, classify

CANDIDATES = 20
# Reciprocal Rank Fusion: each list adds 1 / (RRF_K + rank). It needs only the order, so the
# two kinds of score never have to be compared. 60 is the value commonly used.
RRF_K = 60

# The keyword query joins words with OR: a question has words the document does not.
_SEARCH = text(
    """
    WITH eligible AS (
        SELECT c.*, d.filename, d.media_type,
               1 - (c.embedding <=> CAST(:vector AS vector)) AS similarity
        FROM chunks c JOIN documents d ON d.id = c.document_id
        WHERE d.status = 'ready'
          AND (CAST(:document_ids AS uuid[]) IS NULL
               OR d.id = ANY(CAST(:document_ids AS uuid[])))
    ),
    words AS (
        SELECT CAST(replace(CAST(plainto_tsquery('english', :query) AS text), '&', '|')
                    AS tsquery) AS query
    ),
    by_meaning AS (
        SELECT id, row_number() OVER (ORDER BY similarity DESC, id) AS rank
        FROM eligible ORDER BY rank LIMIT :candidates
    ),
    by_keyword AS (
        SELECT id, row_number() OVER (
            ORDER BY ts_rank_cd(search, words.query) DESC, id) AS rank
        FROM eligible, words WHERE search @@ words.query
        ORDER BY rank LIMIT :candidates
    )
    SELECT e.id, e.document_id, e.filename, e.media_type, e.section, e.location_start,
           e.location_end, e.text, e.similarity,
           coalesce(1.0 / (:rrf_k + m.rank), 0) + coalesce(1.0 / (:rrf_k + k.rank), 0) AS score
    FROM eligible e
    LEFT JOIN by_meaning m ON m.id = e.id
    LEFT JOIN by_keyword k ON k.id = e.id
    WHERE m.id IS NOT NULL OR k.id IS NOT NULL
    ORDER BY score DESC, e.similarity DESC, e.id
    """
)


async def search_documents(
    session: AsyncSession,
    query: str,
    *,
    limit: int = 6,
    document_ids: Sequence[UUID] | None = None,
) -> SearchResult:
    """Best passages first. `document_ids` limits the search; None means all documents."""
    vector = await _embed(query)
    rows = await session.execute(
        _SEARCH,
        {
            "vector": str(vector),
            "query": query,
            "document_ids": None if document_ids is None else [str(i) for i in document_ids],
            "candidates": CANDIDATES,
            "rrf_k": RRF_K,
        },
    )
    candidates = rows.all()
    cutoff = get_settings().min_similarity
    return SearchResult(
        passages=[_passage(row) for row in candidates if row.similarity >= cutoff][:limit],
        best_similarity=max((round(row.similarity, 3) for row in candidates), default=None),
    )


def _passage(row) -> Passage:
    return Passage(
        chunk_id=row.id,
        document_id=row.document_id,
        filename=row.filename,
        location=format_location(row.media_type, row.location_start, row.location_end),
        section=row.section,
        similarity=round(row.similarity, 3),
        text=row.text,
    )


def format_location(media_type: str, start: int, end: int) -> str:
    unit = "page" if media_type == PDF else "line"
    return f"{unit} {start}" if start == end else f"{unit}s {start}–{end}"


async def _embed(query: str) -> list[float]:
    try:
        return await get_embeddings().aembed_query(query)
    except MissingSettingError as error:
        raise AppError(503, "not_configured", f"Document search is off. {error}.") from error
    except Exception as error:
        message = {
            LLMProblem.DAILY_QUOTA: "The free daily limit of the AI service is used up. "
            "Try again tomorrow.",
            LLMProblem.REJECTED: "The AI service refused the request. Check the API key and "
            "model settings.",
            LLMProblem.BUSY: "The AI service is busy. Please try again in a moment.",
        }[classify(error)]
        raise AppError(503, "embedding_unavailable", message) from error
