"""Conversations and the record of their turns. Running a turn is in turns.py."""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.config import get_settings
from app.resources.chat.models import ChatTurn, Conversation
from app.resources.chat.schemas import ConversationDetail, ConversationOut, TurnOut
from app.utils.db.postgres import get_engine
from app.utils.errors import AppError

LIST_LIMIT = 50
TITLE_CHARS = 60
MAX_MESSAGE_CHARS = 4000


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
        # Nobody holds the lock, so a turn still marked running has died.
        if await session.scalar(select(func.pg_try_advisory_xact_lock(_key(conversation_id)))):
            await _settle(session, conversation_id)
        turns = await session.scalars(
            select(ChatTurn)
            .where(ChatTurn.conversation_id == conversation_id)
            .order_by(ChatTurn.created_at)
        )
    return ConversationDetail(
        **ConversationOut.model_validate(conversation).model_dump(),
        turns=[TurnOut.model_validate(turn) for turn in turns],
    )


def clean_message(text: str) -> str:
    """Without characters that Postgres can't store."""
    text = text.encode(errors="ignore").decode().replace("\x00", "").strip()
    if not text:
        raise AppError(422, "empty_message", "Please write a message first.")
    if len(text) > MAX_MESSAGE_CHARS:
        raise AppError(
            422, "message_too_long", f"This message is longer than {MAX_MESSAGE_CHARS} characters."
        )
    return text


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


async def start_turn(session: AsyncSession, conversation_id: UUID, turn: ChatTurn) -> None:
    """Only while holding the lock."""
    async with session.begin():
        conversation = await _get(session, conversation_id)
        await _check_rate(session)
        await _settle(session, conversation_id)
        conversation.title = conversation.title or _title(turn.question)
        conversation.updated_at = func.now()
        session.add(turn)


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


async def _check_rate(session: AsyncSession) -> None:
    recent = await session.scalar(
        select(func.count())
        .select_from(ChatTurn)
        .where(ChatTurn.created_at > func.now() - timedelta(minutes=1))
    )
    if recent >= get_settings().chat_turns_per_minute:
        raise AppError(
            429, "too_many_messages", "Too many questions right now. Please wait a minute."
        )


async def _settle(session: AsyncSession, conversation_id: UUID) -> None:
    await session.execute(
        update(ChatTurn)
        .where(ChatTurn.conversation_id == conversation_id, ChatTurn.status == "running")
        .values(status="interrupted")
    )


def _title(question: str) -> str:
    line = " ".join(question.split())
    return line if len(line) <= TITLE_CHARS else line[: TITLE_CHARS - 1].rstrip() + "…"


def _key(conversation_id: UUID):
    # The seed 1 keeps these apart from the locks on documents.
    return func.hashtextextended(str(conversation_id), 1)
