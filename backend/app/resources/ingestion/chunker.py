"""Cuts text into chunks that follow the document's sections and keep their location."""

import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

from app.resources.ingestion.extractor import Line

# About 4 characters per token: chunks of 500 tokens that share 80 with the next one.
MAX_CHARS = 2000
OVERLAP_CHARS = 320
# A heading starts a new chunk only if the current one is at least this long, so that a
# table of contents does not turn into many tiny chunks.
MIN_CHARS = 200

_MARKDOWN = re.compile(r"^#{1,6}\s+(?P<title>\S.*?)\s*#*$")
_NUMBERED = re.compile(r"^\d{1,2}(\.\d{1,2})*[.)]?\s+[A-Z][^.!?:;,]{1,70}$")
_CAPITALS = re.compile(r"^[A-Z][A-Z0-9 &/'-]{3,59}$")


@dataclass(frozen=True)
class ChunkDraft:
    text: str
    section: str | None
    location_start: int
    location_end: int

    @property
    def text_to_embed(self) -> str:
        """The section title gives a chunk from the middle of a section its context."""
        if not self.section or self.section in self.text:
            return self.text
        return f"{self.section}\n{self.text}"


@dataclass(frozen=True)
class _Piece:
    text: str
    location: int
    section: str | None
    is_heading: bool


def chunk_lines(lines: Iterable[Line]) -> list[ChunkDraft]:
    chunks: list[ChunkDraft] = []
    buffer: list[_Piece] = []
    has_new_text = False
    for piece in _pieces(lines):
        starts_section = piece.is_heading and _size(buffer) >= MIN_CHARS
        if starts_section or _size(buffer) + len(piece.text) > MAX_CHARS:
            if has_new_text:
                chunks.append(_draft(buffer))
            buffer = [] if starts_section else _overlap(buffer)
            has_new_text = False
        buffer.append(piece)
        has_new_text = True
    if has_new_text:
        chunks.append(_draft(buffer))
    return chunks


def _pieces(lines: Iterable[Line]) -> Iterator[_Piece]:
    section: str | None = None
    for line in lines:
        text = line.text.strip()
        title = _heading(text)
        if title:
            section = title
        for part in _split(text):
            yield _Piece(part, line.location, section, bool(title))


def _heading(text: str) -> str | None:
    if match := _MARKDOWN.match(text):
        return match["title"]
    if _NUMBERED.match(text) or _CAPITALS.match(text):
        return text
    return None


def _split(text: str) -> Iterator[str]:
    """Breaks a very long line, at a sentence end or a space where possible."""
    while len(text) > OVERLAP_CHARS:
        window = text[:OVERLAP_CHARS]
        cut = max(window.rfind(mark) for mark in (". ", "! ", "? ")) + 1
        if cut < OVERLAP_CHARS // 2:
            cut = window.rfind(" ")
        if cut <= 0:
            cut = OVERLAP_CHARS
        yield text[:cut].strip()
        text = text[cut:].strip()
    if text:
        yield text


def _overlap(buffer: list[_Piece]) -> list[_Piece]:
    kept: list[_Piece] = []
    for piece in reversed(buffer):
        if _size(kept) + len(piece.text) > OVERLAP_CHARS:
            break
        kept.insert(0, piece)
    return kept


def _size(pieces: list[_Piece]) -> int:
    return sum(len(piece.text) + 1 for piece in pieces)


def _draft(pieces: list[_Piece]) -> ChunkDraft:
    # A chunk can hold several short sections; name them all.
    sections = dict.fromkeys(piece.section for piece in pieces if piece.section)
    return ChunkDraft(
        text="\n".join(piece.text for piece in pieces),
        section=", ".join(sections) or None,
        location_start=pieces[0].location,
        location_end=pieces[-1].location,
    )
