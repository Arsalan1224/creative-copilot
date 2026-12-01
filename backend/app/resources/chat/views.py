import json
from collections.abc import AsyncIterator
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, Request, status
from fastapi.responses import StreamingResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app.resources.chat import services, turns
from app.resources.chat.schemas import (
    ConversationDetail,
    ConversationOut,
    MessageIn,
    TitleIn,
    TurnOut,
)
from app.resources.engine.agent import forget
from app.resources.retrieval.schemas import SourceContext
from app.resources.retrieval.services import get_source
from app.utils.db.postgres import get_session

router = APIRouter(prefix="/conversations", tags=["chat"])
Session = Annotated[AsyncSession, Depends(get_session)]
Visitor = Annotated[UUID | None, Header()]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create(session: Session, x_visitor_id: Visitor = None) -> ConversationOut:
    return await services.create(session, x_visitor_id)


@router.get("")
async def list_recent(
    session: Session, x_visitor_id: Annotated[UUID, Header()]
) -> list[ConversationOut]:
    return await services.list_recent(session, x_visitor_id)


@router.get("/{conversation_id}")
async def get_detail(conversation_id: UUID, session: Session) -> ConversationDetail:
    return await services.get_detail(session, conversation_id)


@router.patch("/{conversation_id}")
async def rename(
    conversation_id: UUID, body: TitleIn, session: Session, x_visitor_id: Visitor = None
) -> ConversationOut:
    return await services.rename(session, conversation_id, x_visitor_id, body.title)


@router.delete("/{conversation_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete(
    conversation_id: UUID, session: Session, request: Request, x_visitor_id: Visitor = None
) -> None:
    await services.delete(session, conversation_id, x_visitor_id)
    await forget(request.app.state.pool, conversation_id)


@router.delete("/{conversation_id}/uploads/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_file(
    conversation_id: UUID, document_id: UUID, session: Session, x_visitor_id: Visitor = None
) -> None:
    await services.remove_file(session, conversation_id, x_visitor_id, document_id)


@router.get("/{conversation_id}/sources/{chunk_id}")
async def source(conversation_id: UUID, chunk_id: UUID, session: Session) -> SourceContext:
    return await get_source(session, conversation_id, chunk_id)


@router.post("/{conversation_id}/messages")
async def ask(
    conversation_id: UUID, message: MessageIn, session: Session, request: Request
) -> TurnOut:
    """The whole answer at once. Used by the evaluation."""
    turn = await turns.start(session, request.app.state.pool, conversation_id, message.text)
    return await turn.wait()


@router.post("/{conversation_id}/messages/stream")
async def ask_stream(
    conversation_id: UUID, message: MessageIn, session: Session, request: Request
) -> StreamingResponse:
    """Server-Sent Events: start, thinking, tool_start, tool_end, token, reset, then done or error.

    `reset` means that the tokens so far were not the answer. Closing the connection stops the turn.
    """
    turn = await turns.start(session, request.app.state.pool, conversation_id, message.text)
    return StreamingResponse(
        _sse(turn),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


async def _sse(turn: turns.Turn) -> AsyncIterator[str]:
    try:
        async for event in turn.events():
            if event is None:
                yield ": ping\n\n"
            else:
                yield f"event: {event.type}\ndata: {json.dumps(event.data)}\n\n"
    finally:
        turn.stop()
