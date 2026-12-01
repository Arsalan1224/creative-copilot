"""Create conversations, their documents and their turns, and what the limits count."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def _now(name: str) -> sa.Column:
    return sa.Column(name, sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now())


def _parent(name: str, table: str, **options: bool) -> sa.Column:
    key = sa.ForeignKey(f"{table}.id", ondelete="CASCADE")
    return sa.Column(name, sa.Uuid(), key, nullable=False, **options)


def upgrade() -> None:
    op.create_table(
        "conversations",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("visitor_id", sa.Uuid(), nullable=True),
        sa.Column("title", sa.String(), nullable=True),
        _now("created_at"),
        _now("updated_at"),
    )
    op.create_index("ix_conversations_visitor_id", "conversations", ["visitor_id"])
    op.create_table(
        "conversation_documents",
        _parent("conversation_id", "conversations", primary_key=True),
        _parent("document_id", "documents", primary_key=True),
        sa.Column("filename", sa.String(), nullable=False),
        _now("created_at"),
    )
    op.create_table(
        "chat_turns",
        sa.Column("id", sa.Uuid(), primary_key=True),
        _parent("conversation_id", "conversations"),
        sa.Column("question", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False, server_default="running"),
        sa.Column("answer", sa.String(), nullable=False, server_default=""),
        sa.Column("timeline", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("citations", postgresql.JSONB(), nullable=False, server_default="[]"),
        sa.Column("error", sa.String(), nullable=True),
        sa.Column("trace_id", sa.String(), nullable=True),
        sa.Column("input_tokens", sa.Integer(), nullable=True),
        sa.Column("output_tokens", sa.Integer(), nullable=True),
        sa.Column("cost", sa.Numeric(12, 6), nullable=True),
        sa.Column("thinking_ms", sa.Integer(), nullable=True),
        sa.Column("latency_ms", sa.Integer(), nullable=True),
        _now("created_at"),
        sa.CheckConstraint(
            "status IN ('running', 'done', 'error', 'interrupted')", name="chat_turns_status"
        ),
    )
    op.create_index("chat_turns_conversation", "chat_turns", ["conversation_id", "created_at"])
    op.create_table(
        "usage_events",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("kind", sa.String(), nullable=False),
        _now("created_at"),
    )
    op.create_index("usage_events_kind", "usage_events", ["kind", "created_at"])


def downgrade() -> None:
    op.drop_table("usage_events")
    op.drop_table("chat_turns")
    op.drop_table("conversation_documents")
    op.drop_table("conversations")
