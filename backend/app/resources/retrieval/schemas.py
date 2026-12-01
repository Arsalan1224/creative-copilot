from uuid import UUID

from pydantic import BaseModel


class Passage(BaseModel):
    chunk_id: UUID
    document_id: UUID
    filename: str
    location: str  # "page 3", "lines 12–20" or "00:05–00:10"
    section: str | None
    similarity: float | None  # None if the whole document was read
    text: str


class SearchResult(BaseModel):
    passages: list[Passage]
    # How close the best candidate was, even if it was not close enough to be returned.
    best_similarity: float | None
    embedding_tokens: int = 0


class SourceContext(BaseModel):
    chunk_id: UUID
    document_id: UUID
    filename: str
    media_type: str
    location: str
    location_start: int  # the page a PDF should be opened at, or the second of a video
    section: str | None
    before: str
    text: str
    after: str
