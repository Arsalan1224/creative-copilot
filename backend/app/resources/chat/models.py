from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Numeric, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.utils.db.base_model import Base


class Conversation(Base):
    """A chat. Its id is also the LangGraph thread id, where the agent's memory lives."""

    __tablename__ = "conversations"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    # A random id made by the browser, so that the list of chats shows only its own.
    visitor_id: Mapped[UUID | None] = mapped_column(index=True)
    title: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ConversationDocument(Base):
    """A file in a chat, under the name this user gave it. The file itself is stored once."""

    __tablename__ = "conversation_documents"

    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    filename: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class ChatTurn(Base):
    """One question and its answer, with everything the screen shows about it."""

    __tablename__ = "chat_turns"
    __table_args__ = (
        CheckConstraint(
            "status IN ('running', 'done', 'error', 'interrupted')", name="chat_turns_status"
        ),
        Index("chat_turns_conversation", "conversation_id", "created_at"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    conversation_id: Mapped[UUID] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    question: Mapped[str]
    status: Mapped[str] = mapped_column(default="running", server_default="running")
    answer: Mapped[str] = mapped_column(default="", server_default="")
    timeline: Mapped[list[dict[str, Any]]] = mapped_column(JSONB, default=list, server_default="[]")
    citations: Mapped[list[dict[str, Any]]] = mapped_column(
        JSONB, default=list, server_default="[]"
    )
    error: Mapped[str | None]
    trace_id: Mapped[str | None]
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    cost: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    thinking_ms: Mapped[int | None]  # until the answer started
    latency_ms: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
