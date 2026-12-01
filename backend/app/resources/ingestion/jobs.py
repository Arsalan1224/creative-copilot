"""The state of a document's processing. Postgres is the source of truth, not the queue.

queued -> processing -> ready | failed

A queue can lose a message or deliver it twice, and a worker can die at any point, so every
change here is safe to repeat and nothing stays in "processing" without a live worker.
"""

import logging
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Connection, Select, delete, func, insert, select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.resources.chat.models import ConversationDocument
from app.resources.ingestion.chunker import ChunkDraft
from app.resources.ingestion.errors import DocumentRemoved
from app.resources.ingestion.models import Chunk
from app.resources.uploads.models import Document, DocumentBlob
from app.utils.db.postgres import get_sync_engine
from app.utils.langfuse_client import observe

logger = logging.getLogger(__name__)
MAX_ATTEMPTS = 3
CRASHED = "Processing this file stopped unexpectedly several times. It may be too complex to read."
# How long without news before a document counts as stuck.
QUEUED_STALE_S = 120
PROCESSING_STALE_S = 15


@dataclass(frozen=True)
class ClaimedDocument:
    id: UUID
    filename: str
    media_type: str
    data: bytes
    attempts: int
    size_bytes: int
    conversation_id: UUID | None  # the first chat it was added to


@contextmanager
def claim(document_id: UUID) -> Iterator[ClaimedDocument | None]:
    """Locks the document for this worker, or yields None if there is nothing to do.

    The lock belongs to the connection, so Postgres releases it by itself if the worker dies.
    """
    engine = get_sync_engine().execution_options(isolation_level="AUTOCOMMIT")
    with engine.connect() as connection:
        if not connection.scalar(select(func.pg_try_advisory_lock(_key(document_id)))):
            logger.info("Document %s is already being processed", document_id)
            yield None
            return
        try:
            yield _start_attempt(document_id)
        finally:
            _unlock(connection, document_id)


def _start_attempt(document_id: UUID) -> ClaimedDocument | None:
    with Session(get_sync_engine()) as session, session.begin():
        document = session.scalar(
            select(Document).where(Document.id == document_id).with_for_update()
        )
        if document is None or document.status in ("ready", "failed"):
            return None
        if document.attempts >= MAX_ATTEMPTS:
            document.updated_at = func.now()
            _give_up(session, document)
            return None
        # Saved before the work starts, so an attempt that crashes the worker also counts.
        document.status, document.stage = "processing", "reading"
        document.attempts += 1
        document.updated_at = func.now()
        data = session.scalar(
            select(DocumentBlob.data).where(DocumentBlob.document_id == document_id)
        )
        return ClaimedDocument(
            document.id,
            document.filename,
            document.media_type,
            data or b"",
            document.attempts,
            document.size_bytes,
            _first_chat(session, document.id),
        )


def set_stage(document_id: UUID, stage: str) -> None:
    if not _set(document_id, stage=stage):
        raise DocumentRemoved


def finish(
    document_id: UUID,
    chunks: Sequence[ChunkDraft],
    vectors: Sequence[list[float]],
    *,
    page_count: int | None,
    warning: str | None,
) -> None:
    """Replaces the document's chunks, so running twice leaves one set."""
    rows = [
        {
            "document_id": document_id,
            "position": position,
            "section": chunk.section,
            "location_start": chunk.location_start,
            "location_end": chunk.location_end,
            "text": chunk.text,
            "embedding": vector,
        }
        for position, (chunk, vector) in enumerate(zip(chunks, vectors, strict=True), start=1)
    ]
    with Session(get_sync_engine()) as session, session.begin():
        # Locked, so that it can't be removed between the check and the new chunks.
        own = select(Document.id).where(Document.id == document_id).with_for_update()
        if session.scalar(own) is None:
            raise DocumentRemoved
        session.execute(delete(Chunk).where(Chunk.document_id == document_id))
        session.execute(insert(Chunk), rows)
        session.execute(
            update(Document)
            .where(Document.id == document_id)
            .values(
                status="ready",
                stage=None,
                error=None,
                warning=warning,
                page_count=page_count,
                chunk_count=len(rows),
                updated_at=func.now(),
            )
        )


def fail(document_id: UUID, message: str) -> None:
    _set(document_id, status="failed", stage=None, error=message)


def requeue(document_id: UUID) -> None:
    _set(document_id, status="queued", stage=None)


def recover_unfinished(
    enqueue: Callable[[UUID], object], *, queued_stale_s: int = QUEUED_STALE_S
) -> int:
    """Queues documents again whose message was lost or whose worker died."""
    with Session(get_sync_engine()) as session, session.begin():
        stuck = [
            document
            for document in session.scalars(_stale(queued_stale_s))
            # A held lock means a worker is alive and busy with it.
            if session.scalar(select(func.pg_try_advisory_xact_lock(_key(document.id))))
        ]
        to_queue = []
        for document in stuck:
            document.updated_at = func.now()
            document.stage = None
            if document.attempts >= MAX_ATTEMPTS:
                _give_up(session, document)
            else:
                document.status = "queued"
                to_queue.append(document.id)
    for document_id in to_queue:
        logger.warning("Document %s was stuck, queued again", document_id)
        enqueue(document_id)
    return len(to_queue)


def _stale(queued_stale_s: int) -> Select[tuple[Document]]:
    def older_than(seconds: int):
        return Document.updated_at <= func.now() - func.make_interval(0, 0, 0, 0, 0, 0, seconds)

    queued = (Document.status == "queued") & older_than(queued_stale_s)
    processing = (Document.status == "processing") & older_than(PROCESSING_STALE_S)
    return select(Document).where(queued | processing).with_for_update(skip_locked=True)


def trace(document: Document | ClaimedDocument, conversation_id: UUID | None):
    """The trace of one attempt, grouped with the chat the file was uploaded in."""
    return observe(
        "ingest_document",
        as_type="chain",
        session_id=str(conversation_id) if conversation_id else None,
        tags=[get_settings().app_env],
        input={"file": document.filename},
        metadata={
            "document_id": str(document.id),
            "media_type": document.media_type,
            "size_bytes": document.size_bytes,
            "attempt": document.attempts,
        },
    )


def _give_up(session: Session, document: Document) -> None:
    """Attempts that crashed left no trace of their own, so this one says what happened."""
    document.status, document.error = "failed", CRASHED
    with trace(document, _first_chat(session, document.id)) as root:
        root.update(level="ERROR", status_message=CRASHED)


def _first_chat(session: Session, document_id: UUID) -> UUID | None:
    return session.scalar(
        select(ConversationDocument.conversation_id)
        .where(ConversationDocument.document_id == document_id)
        .order_by(ConversationDocument.created_at)
        .limit(1)
    )


def _set(document_id: UUID, **values: object) -> bool:
    """Returns False if the document was removed."""
    with Session(get_sync_engine()) as session, session.begin():
        result = session.execute(
            update(Document)
            .where(Document.id == document_id)
            .values(**values, updated_at=func.now())
        )
        return result.rowcount > 0


def _key(document_id: UUID):
    return func.hashtextextended(str(document_id), 0)


def _unlock(connection: Connection, document_id: UUID) -> None:
    try:
        connection.execute(select(func.pg_advisory_unlock(_key(document_id))))
    except Exception:  # the connection is gone, and the lock went with it
        logger.warning("Lock of document %s was lost", document_id, exc_info=True)
        connection.invalidate()
