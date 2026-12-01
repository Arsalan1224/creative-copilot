"""Who may use a chat. Checked once, for every address below /conversations/{conversation_id}."""

import hashlib
from typing import Annotated
from uuid import UUID

from fastapi import Depends, Header
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.resources.chat.models import Conversation
from app.utils.db.postgres import get_session
from app.utils.errors import AppError


def chat_not_found() -> AppError:
    return AppError(
        404,
        "conversation_not_found",
        "This chat doesn't exist, or it was started in another browser.",
    )


async def own_chat(
    conversation_id: UUID,
    session: Annotated[AsyncSession, Depends(get_session)],
    x_visitor_id: Annotated[UUID | None, Header()] = None,
) -> None:
    """Someone else's chat looks the same as one that doesn't exist."""
    # Its own transaction, so that the endpoint can start another.
    async with session.begin():
        owner = await session.scalar(
            select(Conversation.visitor_id).where(Conversation.id == conversation_id)
        )
    if owner is None or owner != x_visitor_id:
        raise chat_not_found()


def pseudonym(visitor_id: UUID | None) -> str | None:
    """The visitor's id opens their chats, so traces and counters get this instead."""
    return hashlib.sha256(visitor_id.bytes).hexdigest()[:16] if visitor_id else None
