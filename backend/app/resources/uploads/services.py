import asyncio
import hashlib
import logging
import time
from urllib.parse import quote
from uuid import UUID

from sqlalchemy import Select, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.resources.chat.models import Conversation, ConversationDocument
from app.resources.ingestion import jobs
from app.resources.ingestion.extractor import PDF, decode
from app.resources.uploads.models import Document, DocumentBlob
from app.resources.uploads.schemas import DocumentOut
from app.resources.uploads.validation import check_file, safe_filename
from app.utils.errors import AppError
from app.worker.tasks import enqueue_document

logger = logging.getLogger(__name__)
ENQUEUE_TIMEOUT_S = 5
RECOVERY_INTERVAL_S = 10
LIST_LIMIT = 100
QUEUE_DOWN = "Processing is not available right now. Please upload the file again in a moment."
_last_recovery = float("-inf")


async def upload(
    session: AsyncSession, conversation_id: UUID, filename: str, data: bytes
) -> tuple[DocumentOut, bool]:
    """Adds the file to the chat. The flag says whether processing was started.

    The same file is stored once. If it failed before, it is processed again.
    """
    filename = safe_filename(filename)
    media_type = check_file(filename, data)
    async with session.begin():
        if await session.get(Conversation, conversation_id) is None:
            raise AppError(404, "conversation_not_found", "There is no such conversation.")
        document_id, start = await _store(session, filename, media_type, data)
        link = {"conversation_id": conversation_id, "document_id": document_id}
        # A file uploaded again under another name gets the new name, in this chat only.
        await session.execute(
            insert(ConversationDocument)
            .values(**link, filename=filename)
            .on_conflict_do_update(index_elements=list(link), set_={"filename": filename})
        )
    if start:
        await _queue(session, document_id)
    return await get_document(session, conversation_id, document_id), start


async def get_document(
    session: AsyncSession, conversation_id: UUID, document_id: UUID
) -> DocumentOut:
    rows = await session.execute(
        _in_chat(conversation_id).where(Document.id == document_id),
        execution_options={"populate_existing": True},
    )
    row = rows.one_or_none()
    if row is None:
        raise AppError(404, "document_not_found", "There is no such document.")
    return _out(*row)


async def list_documents(session: AsyncSession, conversation_id: UUID) -> list[DocumentOut]:
    """The chat's files, newest first."""
    query = _in_chat(conversation_id).order_by(ConversationDocument.created_at.desc())
    return [_out(*row) for row in await session.execute(query.limit(LIST_LIMIT))]


async def get_file(
    session: AsyncSession, conversation_id: UUID, document_id: UUID
) -> tuple[bytes, dict[str, str]]:
    """The original file and its headers. Text is always plain, so it can't run as a page."""
    document = await get_document(session, conversation_id, document_id)
    data = await session.scalar(
        select(DocumentBlob.data).where(DocumentBlob.document_id == document_id)
    )
    content_type = PDF
    if document.media_type != PDF:
        data, content_type = decode(data).encode(), "text/plain; charset=utf-8"
    return data, {
        "Content-Type": content_type,
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(document.filename, safe='')}",
        "X-Content-Type-Options": "nosniff",
    }


def _in_chat(conversation_id: UUID) -> Select[tuple[Document, ConversationDocument]]:
    return (
        select(Document, ConversationDocument)
        .join(ConversationDocument, ConversationDocument.document_id == Document.id)
        .where(ConversationDocument.conversation_id == conversation_id)
    )


def _out(document: Document, link: ConversationDocument) -> DocumentOut:
    out = DocumentOut.model_validate(document)
    return out.model_copy(update={"filename": link.filename, "created_at": link.created_at})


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


async def _store(
    session: AsyncSession, filename: str, media_type: str, data: bytes
) -> tuple[UUID, bool]:
    digest = hashlib.sha256(data).hexdigest()
    new_document = {
        "filename": filename,
        "media_type": media_type,
        "sha256": digest,
        "size_bytes": len(data),
    }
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
        .values(status="queued", attempts=0, error=None, updated_at=func.now())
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
