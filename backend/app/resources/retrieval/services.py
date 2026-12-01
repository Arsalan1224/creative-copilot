"""Finds passages by meaning and by keyword, and drops those that are not about the question."""

from typing import Any
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.resources.chat.models import ConversationDocument
from app.resources.ingestion.extractor import PDF
from app.resources.ingestion.models import Chunk
from app.resources.ingestion.mp4 import is_video
from app.resources.retrieval.schemas import Passage, SearchResult, SourceContext
from app.resources.uploads.models import Document
from app.utils.errors import AppError
from app.utils.langfuse_client import embedding_usage, observe
from app.utils.llm import MissingSettingError, get_embeddings
from app.utils.llm_errors import MESSAGES, classify
from app.utils.llm_pricing import estimate_tokens

CANDIDATES = 20
# Reciprocal Rank Fusion: each list adds 1 / (RRF_K + rank). It needs only the order, so the
# two kinds of score never have to be compared. 60 is the value commonly used.
RRF_K = 60

# The keyword query joins words with OR: a question has words the document does not.
_SEARCH = text(
    """
    WITH eligible AS (
        SELECT c.*, cd.filename, d.media_type,
               1 - (c.embedding <=> CAST(:vector AS vector)) AS similarity
        FROM conversation_documents cd
        JOIN documents d ON d.id = cd.document_id
        JOIN chunks c ON c.document_id = d.id
        WHERE cd.conversation_id = :conversation_id AND d.status = 'ready'
          AND (CAST(:document_id AS uuid) IS NULL OR d.id = :document_id)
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
    conversation_id: UUID,
    query: str,
    *,
    document_id: UUID | None = None,
    limit: int = 6,
) -> SearchResult:
    """The best passages from the chat's own files, or from one of them, best first."""
    vector, tokens = await _embed(query)
    cutoff = get_settings().min_similarity
    with observe("find_passages", as_type="retriever", input=query) as step:
        rows = await session.execute(
            _SEARCH,
            {
                "vector": str(vector),
                "query": query,
                "conversation_id": conversation_id,
                "document_id": document_id,
                "candidates": CANDIDATES,
                "rrf_k": RRF_K,
            },
        )
        candidates = rows.all()
        found = [row for row in candidates if row.similarity >= cutoff][:limit]
        step.update(
            # With the ones that were dropped: they show why something was not found.
            output=[_candidate(row, returned=row in found) for row in candidates],
            metadata={"min_similarity": cutoff, "returned": len(found)},
        )
    return SearchResult(
        passages=[_passage(row) for row in found],
        best_similarity=max((round(row.similarity, 3) for row in candidates), default=None),
        embedding_tokens=tokens,
    )


def _candidate(row, *, returned: bool) -> dict[str, Any]:
    return {
        **_passage(row).model_dump(mode="json", exclude={"document_id"}),
        "rank_score": round(float(row.score), 4),
        "returned": returned,
    }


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
    if is_video(media_type):
        return _clock(start) if start == end else f"{_clock(start)}–{_clock(end)}"
    unit = "page" if media_type == PDF else "line"
    return f"{unit} {start}" if start == end else f"{unit}s {start}–{end}"


def _clock(seconds: int) -> str:
    return f"{seconds // 60:02}:{seconds % 60:02}"


async def _embed(query: str) -> tuple[list[float], int]:
    """The vector, and the tokens it took (estimated)."""
    model, tokens = get_settings().embedding_model, estimate_tokens([query])
    try:
        with observe("embed_query", as_type="embedding", input=query) as step:
            vector = await get_embeddings().aembed_query(query)
            step.update(**embedding_usage(model, tokens), output={"dimensions": len(vector)})
    except MissingSettingError as error:
        raise AppError(503, "not_configured", f"Document search is off. {error}.") from error
    except Exception as error:
        message = MESSAGES[classify(error)]
        raise AppError(503, "embedding_unavailable", message) from error
    return vector, tokens


async def read_document(
    session: AsyncSession, conversation_id: UUID, document_id: UUID
) -> list[Passage]:
    """All passages of one of the chat's files, in order."""
    rows = await session.execute(
        select(Chunk, Document.media_type, ConversationDocument.filename)
        .join(Document, Document.id == Chunk.document_id)
        .join(ConversationDocument, ConversationDocument.document_id == Document.id)
        .where(
            Document.id == document_id,
            Document.status == "ready",
            ConversationDocument.conversation_id == conversation_id,
        )
        .order_by(Chunk.position)
    )
    return [
        Passage(
            chunk_id=chunk.id,
            document_id=document_id,
            filename=filename,
            location=format_location(media_type, chunk.location_start, chunk.location_end),
            section=chunk.section,
            similarity=None,
            text=chunk.text,
        )
        for chunk, media_type, filename in rows
    ]


async def list_sections(session: AsyncSession, conversation_id: UUID) -> dict[UUID, list[str]]:
    """The section names of the chat's files, in reading order."""
    rows = await session.execute(
        select(Chunk.document_id, Chunk.section)
        .join(ConversationDocument, ConversationDocument.document_id == Chunk.document_id)
        .where(ConversationDocument.conversation_id == conversation_id, Chunk.section.is_not(None))
        .order_by(Chunk.document_id, Chunk.position)
    )
    sections: dict[UUID, list[str]] = {}
    for document_id, section in rows:
        names = sections.setdefault(document_id, [])
        if section not in names:
            names.append(section)
    return sections


async def get_source(session: AsyncSession, conversation_id: UUID, chunk_id: UUID) -> SourceContext:
    """A cited passage with the text around it, only from the chat's own files."""
    rows = await session.execute(
        select(Chunk, Document.media_type, ConversationDocument.filename)
        .join(Document, Document.id == Chunk.document_id)
        .join(ConversationDocument, ConversationDocument.document_id == Document.id)
        .where(Chunk.id == chunk_id, ConversationDocument.conversation_id == conversation_id)
    )
    row = rows.one_or_none()
    if row is None:
        raise AppError(404, "source_not_found", "There is no such source.")
    chunk, media_type, filename = row
    around = await session.execute(
        select(Chunk.position, Chunk.text).where(
            Chunk.document_id == chunk.document_id,
            Chunk.position.in_([chunk.position - 1, chunk.position + 1]),
        )
    )
    texts = {position: text.split("\n") for position, text in around}
    lines = chunk.text.split("\n")
    before, after = texts.get(chunk.position - 1, []), texts.get(chunk.position + 1, [])
    return SourceContext(
        chunk_id=chunk.id,
        document_id=chunk.document_id,
        filename=filename,
        media_type=media_type,
        location=format_location(media_type, chunk.location_start, chunk.location_end),
        location_start=chunk.location_start,
        section=chunk.section,
        before="\n".join(before[: len(before) - _shared(before, lines)]),
        text=chunk.text,
        after="\n".join(after[_shared(lines, after) :]),
    )


def _shared(left: list[str], right: list[str]) -> int:
    """How many lines at the end of one chunk are repeated at the start of the next."""
    sizes = range(min(len(left), len(right)), 0, -1)
    return next((n for n in sizes if left[-n:] == right[:n]), 0)
