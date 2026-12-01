from uuid import UUID, uuid4

from pgvector.sqlalchemy import Vector
from sqlalchemy import Computed, ForeignKey, Index, UniqueConstraint
from sqlalchemy.dialects.postgresql import TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from app.config import get_settings
from app.utils.db.base_model import Base


class Chunk(Base):
    """A searchable piece of a document.

    Locations are pages in a PDF, lines in a text file and seconds in a video.
    """

    __tablename__ = "chunks"
    __table_args__ = (
        UniqueConstraint("document_id", "position", name="chunks_document_position"),
        Index("chunks_search", "search", postgresql_using="gin"),
    )

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    document_id: Mapped[UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    position: Mapped[int]
    section: Mapped[str | None]
    location_start: Mapped[int]
    location_end: Mapped[int]
    text: Mapped[str]
    # No vector index: search is exact, which is fast for thousands of chunks and misses nothing.
    embedding: Mapped[list[float]] = mapped_column(Vector(get_settings().embedding_dim))
    search: Mapped[str] = mapped_column(
        TSVECTOR,
        Computed("to_tsvector('english', coalesce(section, '') || ' ' || text)", persisted=True),
    )
