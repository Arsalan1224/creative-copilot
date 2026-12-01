from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class ConversationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    title: str | None
    created_at: datetime
    updated_at: datetime
    # When found by a search: the words around it, if it was found in a message.
    match: str | None = None


class TurnOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    question: str
    status: Literal["running", "done", "error", "interrupted"]
    answer: str
    # Thinking texts and tool steps, in order.
    timeline: list[dict[str, Any]]
    citations: list[dict[str, Any]]
    error: str | None
    trace_id: str | None
    input_tokens: int | None
    output_tokens: int | None
    cost: float | None
    thinking_ms: int | None
    latency_ms: int | None
    created_at: datetime


class ConversationDetail(ConversationOut):
    turns: list[TurnOut]


class TitleIn(BaseModel):
    title: str


class MessageIn(BaseModel):
    text: str
