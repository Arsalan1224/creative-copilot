from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict


class DocumentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    filename: str
    media_type: str
    size_bytes: int
    status: Literal["queued", "processing", "ready", "failed"]
    # While processing: reading, watching the video, embedding 20/64, or saving.
    stage: str | None
    error: str | None
    warning: str | None
    page_count: int | None
    chunk_count: int | None
    created_at: datetime
