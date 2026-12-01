"""Reads a file into lines of text that remember where they came from."""

import codecs
import io
import logging
import unicodedata
from dataclasses import dataclass

from pypdf import PdfReader
from pypdf.errors import PyPdfError

from app.resources.ingestion.errors import IngestionError, TimeLimitReached

logger = logging.getLogger(__name__)
PDF = "application/pdf"
# pypdf logs a warning for every small flaw in a file.
logging.getLogger("pypdf").setLevel(logging.ERROR)


@dataclass(frozen=True)
class Line:
    text: str
    location: int  # page number in a PDF, line number in a text file


@dataclass(frozen=True)
class Extraction:
    lines: list[Line]
    page_count: int | None = None
    warning: str | None = None


def extract(data: bytes, media_type: str) -> Extraction:
    return _extract_pdf(data) if media_type == PDF else _extract_text(data)


def _extract_pdf(data: bytes) -> Extraction:
    reader = _open_pdf(data)
    lines: list[Line] = []
    empty_pages: list[int] = []
    for number, page in enumerate(reader.pages, start=1):
        try:
            text = clean(page.extract_text())
        except TimeLimitReached:
            raise
        except Exception:  # pypdf raises many types; one bad page must not lose the others
            logger.warning("Page %s could not be read", number, exc_info=True)
            text = ""
        page_lines = [Line(line, number) for line in text.splitlines() if line.strip()]
        lines += page_lines
        if not page_lines:
            empty_pages.append(number)
    if not lines:
        raise IngestionError(
            "No text found in this PDF. It may be a scan; upload a version with selectable text."
        )
    count = len(reader.pages)
    warning = None
    if empty_pages:
        listed = ", ".join(map(str, empty_pages[:10])) + ("…" if len(empty_pages) > 10 else "")
        warning = f"{len(empty_pages)} of {count} pages had no readable text (page {listed})."
    return Extraction(lines, count, warning)


def _open_pdf(data: bytes) -> PdfReader:
    try:
        reader = PdfReader(io.BytesIO(data))
        # An empty password opens files that only restrict printing or copying.
        if reader.is_encrypted and not reader.decrypt(""):
            raise IngestionError(
                "This PDF is password-protected. Upload a version without a password."
            )
        _ = len(reader.pages)
    except IngestionError:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, RecursionError, OSError) as error:
        logger.warning("PDF could not be opened", exc_info=True)
        raise IngestionError("This PDF is damaged and could not be opened.") from error
    return reader


def _extract_text(data: bytes) -> Extraction:
    text = clean(decode(data))
    lines = [
        Line(line, number) for number, line in enumerate(text.split("\n"), start=1) if line.strip()
    ]
    if not lines:
        raise IngestionError("This file has no text in it.")
    return Extraction(lines)


def decode(data: bytes) -> str:
    """Text in UTF-8, UTF-16 (with its marker) or, failing those, Windows-1252."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")


def clean(text: str) -> str:
    """Removes characters Postgres rejects or search trips over (null bytes, ligatures)."""
    text = unicodedata.normalize("NFKC", text.replace("\r\n", "\n").replace("\r", "\n"))
    return "".join(
        c for c in text if c in "\n\t" or unicodedata.category(c) not in ("Cc", "Cs", "Co")
    )
