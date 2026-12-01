"""Conversations and the record of their turns. Running a turn is in turns.py."""

import math
import re
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, or_, select, text, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.config import get_settings
from app.resources.chat.access import chat_not_found, pseudonym
from app.resources.chat.models import ChatTurn, Conversation, ConversationDocument
from app.resources.chat.schemas import ConversationDetail, ConversationOut, TurnOut
from app.resources.uploads.services import delete_unused, lock_documents, unlink
from app.utils.db.postgres import get_lock_engine
from app.utils.errors import AppError
from app.utils.rate_limit import quota_day, use

LIST_LIMIT = 50
SEARCH_LIMIT = 20
MATCH_CHARS = 40  # shown on each side of the words found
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


async def search(session: AsyncSession, visitor_id: UUID, query: str) -> list[ConversationOut]:
    """The visitor's chats with these words in the title, a question or an answer."""
    query = _storable(query)

    def has(column):
        return column.icontains(query, autoescape=True)

    in_turn = or_(has(ChatTurn.question), has(ChatTurn.answer))
    rows = await session.scalars(
        select(Conversation)
        .where(
            Conversation.visitor_id == visitor_id,
            Conversation.title.is_not(None),
            or_(
                has(Conversation.title),
                select(ChatTurn.id)
                .where(ChatTurn.conversation_id == Conversation.id, in_turn)
                .exists(),
            ),
        )
        .order_by(Conversation.updated_at.desc())
        .limit(SEARCH_LIMIT)
    )
    found = [ConversationOut.model_validate(row) for row in rows]
    first_turns = await session.execute(
        select(ChatTurn.conversation_id, ChatTurn.question, ChatTurn.answer)
        .ext(distinct_on(ChatTurn.conversation_id))
        .where(ChatTurn.conversation_id.in_([chat.id for chat in found]), in_turn)
        .order_by(ChatTurn.conversation_id, ChatTurn.created_at)
    )
    turns = {id_: (question, answer) for id_, question, answer in first_turns}
    for chat in found:
        # Without one if the title already shows the words.
        if query.lower() not in (chat.title or "").lower():
            parts = (_around(message, query) for message in turns.get(chat.id, ()))
            chat.match = next(filter(None, parts), None)
    return found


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


async def rename(session: AsyncSession, conversation_id: UUID, title: str) -> ConversationOut:
    title = " ".join(_storable(title).split())
    if not title:
        raise AppError(422, "empty_title", "Please write a name first.")
    async with session.begin():
        conversation = await _get(session, conversation_id)
        conversation.title = _title(title)
    return ConversationOut.model_validate(conversation)


async def delete(session: AsyncSession, conversation_id: UUID) -> None:
    """With its turns, and the files that no other chat uses. Refused while it is answering."""
    connection = await lock(conversation_id)
    try:
        async with session.begin():
            conversation = await _get(session, conversation_id)
            document_ids = await lock_documents(session, conversation_id)
            await session.delete(conversation)
            await session.flush()
            await delete_unused(session, document_ids)
    finally:
        await unlock(connection, conversation_id)


async def remove_file(session: AsyncSession, conversation_id: UUID, document_id: UUID) -> None:
    """Takes a file out of the chat, and deletes it if no other chat uses it."""
    connection = await lock(conversation_id)
    try:
        async with session.begin():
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
    connection = await get_lock_engine().connect()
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
        await _check_day(session, conversation.visitor_id)
        await _settle(session, conversation_id)
        conversation.title = conversation.title or _title(turn.question)
        conversation.updated_at = func.now()
        session.add(turn)
        return conversation.visitor_id


async def files_sent_with(session: AsyncSession, conversation_id: UUID, turn_id: UUID) -> list[str]:
    """Names of the files that were added since the question before this one, oldest first."""
    this = await session.scalar(select(ChatTurn.created_at).where(ChatTurn.id == turn_id))
    before = (
        select(func.max(ChatTurn.created_at))
        .where(ChatTurn.conversation_id == conversation_id, ChatTurn.created_at < this)
        .scalar_subquery()
    )
    names = await session.scalars(
        select(ConversationDocument.filename)
        .where(
            ConversationDocument.conversation_id == conversation_id,
            ConversationDocument.created_at <= this,
            or_(before.is_(None), ConversationDocument.created_at > before),
        )
        .order_by(ConversationDocument.created_at)
    )
    return list(names)


async def finish_turn(session: AsyncSession, turn_id: UUID, **values: object) -> TurnOut:
    async with session.begin():
        turn = await session.scalar(
            update(ChatTurn).where(ChatTurn.id == turn_id).values(**values).returning(ChatTurn)
        )
        return TurnOut.model_validate(turn)


async def _get(session: AsyncSession, conversation_id: UUID) -> Conversation:
    conversation = await session.get(Conversation, conversation_id)
    if conversation is None:
        raise chat_not_found()
    return conversation


async def _check_rate(session: AsyncSession) -> None:
    limit = get_settings().chat_turns_per_minute
    if not await use(session, "chat", limit=limit, window=timedelta(minutes=1)):
        raise AppError(
            429, "too_many_messages", "Too many questions right now. Please wait a minute."
        )


async def _check_day(session: AsyncSession, visitor_id: UUID | None) -> None:
    """Keeps one visitor from using up the AI quota that all of them share."""
    settings = get_settings()
    lasted, left = quota_day()
    hours = math.ceil(left / timedelta(hours=1))
    again = f"Please come back in about {hours} hour{'s' if hours > 1 else ''}."
    limit = settings.chat_turns_per_day_and_visitor
    if limit and visitor_id:
        kind = f"chat_day:{pseudonym(visitor_id)}"
        if not await use(session, kind, limit=limit, window=lasted):
            raise AppError(
                429,
                "daily_limit",
                f"You have asked {limit} questions today, the most here. {again}",
            )
    limit = settings.chat_turns_per_day
    if limit and not await use(session, "chat_day", limit=limit, window=lasted):
        raise AppError(429, "daily_limit", f"Today's questions for this demo are used up. {again}")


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


def _around(message: str, query: str) -> str | None:
    """The words found in a message, with some text on each side."""
    plain = " ".join(re.sub(r" ?\[S\d+\]|[*#`|]", "", message).split())
    place = re.search(re.escape(query), plain, re.IGNORECASE)
    if place is None:
        return None
    start, end = max(0, place.start() - MATCH_CHARS), place.end() + MATCH_CHARS
    return f"{'…' if start else ''}{plain[start:end]}{'…' if end < len(plain) else ''}"


def _title(question: str) -> str:
    line = " ".join(question.split())
    return line if len(line) <= TITLE_CHARS else line[: TITLE_CHARS - 1].rstrip() + "…"


def _key(conversation_id: UUID):
    # The seed 1 keeps these apart from the locks on documents.
    return func.hashtextextended(str(conversation_id), 1)
