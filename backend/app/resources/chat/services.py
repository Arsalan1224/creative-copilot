"""Conversations and the record of their turns. Running a turn is in turns.py."""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.config import get_settings
from app.resources.chat.models import ChatTurn, Conversation
from app.resources.chat.schemas import ConversationDetail, ConversationOut, TurnOut
from app.resources.uploads.services import delete_unused, lock_documents, unlink
from app.utils.db.postgres import get_engine
from app.utils.errors import AppError
from app.utils.rate_limit import use

LIST_LIMIT = 50
TITLE_CHARS = 60
MAX_MESSAGE_CHARS = 4000
# pg_locks shows a lock with a 64-bit key as two halves, with objsubid 1.
_LOCK_IS_HELD = text(
    """
    SELECT EXISTS (
        SELECT 1 FROM pg_locks
        WHERE locktype = 'advisory' AND granted AND objsubid = 1
          AND database = (SELECT oid FROM pg_database WHERE datname = current_database())
          AND (classid::bigint << 32) | objid::bigint = hashtextextended(:id, 1)
    )
    """
)


async def create(session: AsyncSession, visitor_id: UUID | None) -> ConversationOut:
    conversation = Conversation(visitor_id=visitor_id)
    async with session.begin():
        session.add(conversation)
    return ConversationOut.model_validate(conversation)


async def list_recent(session: AsyncSession, visitor_id: UUID) -> list[ConversationOut]:
    """The visitor's chats that have a message, last used first."""
    rows = await session.scalars(
        select(Conversation)
        .where(Conversation.visitor_id == visitor_id, Conversation.title.is_not(None))
        .order_by(Conversation.updated_at.desc())
        .limit(LIST_LIMIT)
    )
    return [ConversationOut.model_validate(row) for row in rows]


async def get_detail(session: AsyncSession, conversation_id: UUID) -> ConversationDetail:
    async with session.begin():
        conversation = await _get(session, conversation_id)
        await _settle_dead(session, conversation_id)
        turns = await session.scalars(
            select(ChatTurn)
            .where(ChatTurn.conversation_id == conversation_id)
            .order_by(ChatTurn.created_at)
        )
    return ConversationDetail(
        **ConversationOut.model_validate(conversation).model_dump(),
        turns=[TurnOut.model_validate(turn) for turn in turns],
    )


async def rename(
    session: AsyncSession, conversation_id: UUID, visitor_id: UUID | None, title: str
) -> ConversationOut:
    title = " ".join(_storable(title).split())
    if not title:
        raise AppError(422, "empty_title", "Please write a name first.")
    async with session.begin():
        conversation = await _get_own(session, conversation_id, visitor_id)
        conversation.title = _title(title)
    return ConversationOut.model_validate(conversation)


async def delete(session: AsyncSession, conversation_id: UUID, visitor_id: UUID | None) -> None:
    """With its turns, and the files that no other chat uses. Refused while it is answering."""
    connection = await lock(conversation_id)
    try:
        async with session.begin():
            conversation = await _get_own(session, conversation_id, visitor_id)
            document_ids = await lock_documents(session, conversation_id)
            await session.delete(conversation)
            await session.flush()
            await delete_unused(session, document_ids)
    finally:
        await unlock(connection, conversation_id)


async def remove_file(
    session: AsyncSession, conversation_id: UUID, visitor_id: UUID | None, document_id: UUID
) -> None:
    """Takes a file out of the chat, and deletes it if no other chat uses it."""
    connection = await lock(conversation_id)
    try:
        async with session.begin():
            await _get_own(session, conversation_id, visitor_id)
            if document_id not in await lock_documents(session, conversation_id):
                raise AppError(404, "document_not_found", "There is no such document.")
            await unlink(session, conversation_id, document_id)
            await delete_unused(session, [document_id])
    finally:
        await unlock(connection, conversation_id)


def clean_message(message: str) -> str:
    message = _storable(message).strip()
    if not message:
        raise AppError(422, "empty_message", "Please write a message first.")
    if len(message) > MAX_MESSAGE_CHARS:
        raise AppError(
            422, "message_too_long", f"This message is longer than {MAX_MESSAGE_CHARS} characters."
        )
    return message


async def lock(conversation_id: UUID) -> AsyncConnection:
    """One turn at a time per chat, across all servers.

    The lock belongs to the connection, so Postgres releases it if the server dies.
    """
    connection = await get_engine().connect()
    try:
        await connection.execution_options(isolation_level="AUTOCOMMIT")
        free = await connection.scalar(select(func.pg_try_advisory_lock(_key(conversation_id))))
    except BaseException:
        await connection.invalidate()
        await connection.close()
        raise
    if not free:
        await connection.close()
        raise AppError(409, "still_answering", "The previous question is still being answered.")
    return connection


async def unlock(connection: AsyncConnection, conversation_id: UUID) -> None:
    try:
        await connection.execute(select(func.pg_advisory_unlock(_key(conversation_id))))
    except Exception:  # the connection is gone, and the lock went with it
        await connection.invalidate()
    finally:
        await connection.close()


async def start_turn(session: AsyncSession, conversation_id: UUID, turn: ChatTurn) -> UUID | None:
    """Only while holding the lock. Returns the visitor who owns the chat."""
    async with session.begin():
        conversation = await _get(session, conversation_id)
        await _check_rate(session)
        await _settle(session, conversation_id)
        conversation.title = conversation.title or _title(turn.question)
        conversation.updated_at = func.now()
        session.add(turn)
        return conversation.visitor_id


async def finish_turn(session: AsyncSession, turn_id: UUID, **values: object) -> TurnOut:
    async with session.begin():
        turn = await session.scalar(
            update(ChatTurn).where(ChatTurn.id == turn_id).values(**values).returning(ChatTurn)
        )
        return TurnOut.model_validate(turn)


async def _get(session: AsyncSession, conversation_id: UUID) -> Conversation:
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:
        raise AppError(404, "conversation_not_found", "There is no such conversation.")
    return conversation


async def _get_own(
    session: AsyncSession, conversation_id: UUID, visitor_id: UUID | None
) -> Conversation:
    """Whoever has a chat's link can read it, but only its own browser can change it."""
    conversation = await _get(session, conversation_id)
    if conversation.visitor_id not in (None, visitor_id):
        raise AppError(403, "not_your_chat", "This chat was started in another browser.")
    return conversation


async def _check_rate(session: AsyncSession) -> None:
    limit = get_settings().chat_turns_per_minute
    if not await use(session, "chat", limit=limit, window=timedelta(minutes=1)):
        raise AppError(
            429, "too_many_messages", "Too many questions right now. Please wait a minute."
        )


async def _settle(session: AsyncSession, conversation_id: UUID) -> None:
    await session.execute(
        update(ChatTurn)
        .where(ChatTurn.conversation_id == conversation_id, ChatTurn.status == "running")
        .values(status="interrupted")
    )


async def _settle_dead(session: AsyncSession, conversation_id: UUID) -> None:
    """Marks turns whose server died. Only looks at the lock: taking it, even for a moment,
    would make a question asked at the same time look like a second one.
    """
    running = list(
        await session.scalars(
            select(ChatTurn.id).where(
                ChatTurn.conversation_id == conversation_id, ChatTurn.status == "running"
            )
        )
    )
    # A turn is saved before its lock is released. So if one was running just now and nobody
    # holds the lock, nobody will finish it.
    if not running or await session.scalar(_LOCK_IS_HELD, {"id": str(conversation_id)}):
        return
    await session.execute(
        update(ChatTurn)
        .where(ChatTurn.id.in_(running), ChatTurn.status == "running")
        .values(status="interrupted")
    )


def _storable(value: str) -> str:
    """Without characters that Postgres can't store."""
    return value.encode(errors="ignore").decode().replace("\x00", "")


def _title(question: str) -> str:
    line = " ".join(question.split())
    return line if len(line) <= TITLE_CHARS else line[: TITLE_CHARS - 1].rstrip() + "…"


def _key(conversation_id: UUID):
    # The seed 1 keeps these apart from the locks on documents.
    return func.hashtextextended(str(conversation_id), 1)
