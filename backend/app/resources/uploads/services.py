import asyncio
import hashlib
import logging
import re
import time
from datetime import timedelta
from urllib.parse import quote
from uuid import UUID

from sqlalchemy import Select, delete, func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.resources.chat.access import chat_not_found
from app.resources.chat.models import Conversation, ConversationDocument
from app.resources.ingestion import jobs
from app.resources.ingestion.extractor import PDF, decode
from app.resources.ingestion.mp4 import is_video
from app.resources.uploads.models import Document, DocumentBlob
from app.resources.uploads.schemas import DocumentOut
from app.resources.uploads.validation import check_file, safe_filename
from app.utils.errors import AppError
from app.utils.rate_limit import use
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
            raise chat_not_found()
        document_id, start = await _store(session, filename, media_type, data)
        filename = await _free_name(session, conversation_id, document_id, filename)
        link = {"conversation_id": conversation_id, "document_id": document_id}
        # A file uploaded again under another name gets the new name, in this chat only.
        await session.execute(
            insert(ConversationDocument)
            .values(**link, filename=filename)
            .on_conflict_do_update(index_elements=list(link), set_={"filename": filename})
        )
        await _check_limits(session, conversation_id, processing=start)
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
    content_type = document.media_type
    if document.media_type != PDF and not is_video(document.media_type):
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


async def unlink(session: AsyncSession, conversation_id: UUID, document_id: UUID) -> None:
    await session.execute(
        delete(ConversationDocument).where(
            ConversationDocument.conversation_id == conversation_id,
            ConversationDocument.document_id == document_id,
        )
    )


async def lock_documents(session: AsyncSession, conversation_id: UUID) -> list[UUID]:
    """The chat's files, locked so that nobody can add them to another chat meanwhile."""
    query = (
        select(Document.id)
        .join(ConversationDocument, ConversationDocument.document_id == Document.id)
        .where(ConversationDocument.conversation_id == conversation_id)
        .order_by(Document.id)
        .with_for_update(of=Document)
    )
    return list(await session.scalars(query))


async def delete_unused(session: AsyncSession, document_ids: list[UUID]) -> None:
    """Deletes those that are in no chat any more, with their text and embeddings."""
    is_used = select(ConversationDocument).where(ConversationDocument.document_id == Document.id)
    await session.execute(delete(Document).where(Document.id.in_(document_ids), ~is_used.exists()))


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
    existing_id = await session.scalar(
        select(Document.id)
        .where(Document.sha256 == digest)
        .with_for_update(read=True, key_share=True)  # it can't be deleted until it is linked
    )
    if existing_id is None:  # deleted at this very moment
        return await _store(session, filename, media_type, data)
    return existing_id, False


async def _free_name(
    session: AsyncSession, conversation_id: UUID, document_id: UUID, filename: str
) -> str:
    """The name, with a number if another file of the chat has it: "guide (2).pdf"."""
    # Locked, so that two uploads at once don't get the same name.
    await session.execute(
        select(Conversation.id).where(Conversation.id == conversation_id).with_for_update()
    )
    others = await session.scalars(
        select(func.lower(ConversationDocument.filename)).where(
            ConversationDocument.conversation_id == conversation_id,
            ConversationDocument.document_id != document_id,
        )
    )
    taken, number = set(others), 1
    stem, dot, extension = filename.rpartition(".")
    stem = re.sub(r" \(\d+\)$", "", stem)
    while filename.lower() in taken:
        number += 1
        filename = f"{stem} ({number}){dot}{extension}"
    return filename


async def _check_limits(session: AsyncSession, conversation_id: UUID, *, processing: bool) -> None:
    """Runs after the upload is stored, in the same transaction: an error undoes the upload."""
    settings = get_settings()
    in_chat = await session.scalar(
        select(func.count())
        .select_from(ConversationDocument)
        .where(ConversationDocument.conversation_id == conversation_id)
    )
    if in_chat > settings.max_files_per_chat:
        raise AppError(
            409,
            "too_many_files",
            f"A chat can have {settings.max_files_per_chat} files. Remove one first.",
        )
    if not processing:
        return
    stored = await session.scalar(select(func.sum(Document.size_bytes)))
    if stored > settings.max_stored_mb * 1024 * 1024:
        raise AppError(507, "storage_full", "The storage of this demo is full.")
    window = timedelta(hours=1)
    if not await use(session, "upload", limit=settings.uploads_per_hour, window=window):
        raise AppError(
            429, "too_many_uploads", "Too many uploads right now. Please try again later."
        )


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
