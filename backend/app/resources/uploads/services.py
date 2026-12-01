import asyncio
import hashlib
import logging
import time
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.resources.ingestion import jobs
from app.resources.uploads.models import Document, DocumentBlob
from app.resources.uploads.validation import check_file, safe_filename
from app.utils.errors import AppError
from app.worker.tasks import enqueue_document

logger = logging.getLogger(__name__)
ENQUEUE_TIMEOUT_S = 5
RECOVERY_INTERVAL_S = 10
LIST_LIMIT = 100
QUEUE_DOWN = "Processing is not available right now. Please upload the file again in a moment."
_last_recovery = float("-inf")


async def upload(session: AsyncSession, filename: str, data: bytes) -> tuple[Document, bool]:
    """Stores the file and queues it. The flag says whether processing was started.

    The same file is stored once. If it failed before, it is processed again.
    """
    filename = safe_filename(filename)
    media_type = check_file(filename, data)
    document_id, start = await _save(session, filename, media_type, data)
    if start:
        await _queue(session, document_id)
    return await get_document(session, document_id), start


async def get_document(session: AsyncSession, document_id: UUID) -> Document:
    document = await session.get(Document, document_id, populate_existing=True)
    if document is None:
        raise AppError(404, "document_not_found", "There is no such document.")
    return document


async def list_documents(session: AsyncSession) -> list[Document]:
    """Newest first."""
    query = select(Document).order_by(Document.created_at.desc()).limit(LIST_LIMIT)
    return list(await session.scalars(query))


async def recover_stuck_documents() -> None:
    """Called when a status is read, so recovery does not depend on a worker starting."""
    global _last_recovery
    if time.monotonic() - _last_recovery < RECOVERY_INTERVAL_S:
        return
    _last_recovery = time.monotonic()
    try:
        async with asyncio.timeout(ENQUEUE_TIMEOUT_S):
            await asyncio.to_thread(jobs.recover_unfinished, enqueue_document)
    except Exception:  # reading a status must work even if recovery does not
        logger.exception("Recovery of stuck documents failed")


async def _save(
    session: AsyncSession, filename: str, media_type: str, data: bytes
) -> tuple[UUID, bool]:
    digest = hashlib.sha256(data).hexdigest()
    new_document = {
        "filename": filename,
        "media_type": media_type,
        "sha256": digest,
        "size_bytes": len(data),
    }
    async with session.begin():
        # Safe if the same file arrives twice at once: only one insert wins.
        new_id = await session.scalar(
            insert(Document)
            .values(new_document)
            .on_conflict_do_nothing(index_elements=[Document.sha256])
            .returning(Document.id)
        )
        if new_id:
            session.add(DocumentBlob(document_id=new_id, data=data))
            return new_id, True
        restarted_id = await session.scalar(
            update(Document)
            .where(Document.sha256 == digest, Document.status == "failed")
            .values(
                filename=filename,
                status="queued",
                attempts=0,
                error=None,
                updated_at=func.now(),
            )
            .returning(Document.id)
        )
        if restarted_id:
            return restarted_id, True
        existing_id = await session.scalar(select(Document.id).where(Document.sha256 == digest))
        return existing_id, False


async def _queue(session: AsyncSession, document_id: UUID) -> None:
    try:
        async with asyncio.timeout(ENQUEUE_TIMEOUT_S):
            await asyncio.to_thread(enqueue_document, document_id)
    except Exception as error:  # whatever the queue raises, the document must not stay queued
        logger.exception("Document %s could not be queued", document_id)
        async with session.begin():
            await session.execute(
                update(Document)
                .where(Document.id == document_id, Document.status == "queued")
                .values(status="failed", error=QUEUE_DOWN, updated_at=func.now())
            )
        raise AppError(503, "queue_unavailable", QUEUE_DOWN) from error
