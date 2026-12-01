"""Checks a file by its content, before anything is stored."""

import codecs
import re
import unicodedata

from app.resources.ingestion.extractor import PDF, decode
from app.utils.errors import AppError

TEXT_TYPES = {".txt": "text/plain", ".md": "text/markdown"}
MAX_NAME_LENGTH = 120
# A text file may hold a few odd characters, for example from a bad export.
MAX_CONTROL_SHARE = 0.02


def check_file(filename: str, data: bytes) -> str:
    """Returns the media type, or raises an error that says what is wrong."""
    if not data:
        raise AppError(422, "empty_file", "This file is empty.")
    extension = _extension(filename)
    is_pdf = b"%PDF-" in data[:1024]
    if extension == ".pdf":
        if not is_pdf:
            raise AppError(422, "not_a_pdf", "This file is named .pdf but is not a PDF.")
        return PDF
    if extension in TEXT_TYPES:
        if is_pdf or not _is_text(data):
            raise AppError(422, "not_text", f"This file is named {extension} but is not text.")
        return TEXT_TYPES[extension]
    raise AppError(415, "unsupported_type", "Only PDF, TXT and MD files are supported.")


def safe_filename(name: str) -> str:
    """Only the last part of any path, without control characters, and not too long."""
    name = re.split(r"[/\\]", unicodedata.normalize("NFC", name))[-1]
    name = "".join(c for c in name if unicodedata.category(c)[0] != "C")
    name = re.sub(r"\s+", " ", name).strip()
    extension = _extension(name)
    stem = name[: len(name) - len(extension)].strip(" .") or "document"
    return stem[: MAX_NAME_LENGTH - len(extension)] + extension


def _extension(name: str) -> str:
    match = re.search(r"\.[A-Za-z0-9]{1,8}$", name)
    return match.group().lower() if match else ""


def _is_text(data: bytes) -> bool:
    text = decode(data)
    if not text.strip("\x00"):
        return False
    odd = sum(c not in "\n\r\t\f" and unicodedata.category(c) == "Cc" for c in text)
    return odd / len(text) <= MAX_CONTROL_SHARE and not _is_utf16_without_marker(data)


def _is_utf16_without_marker(data: bytes) -> bool:
    has_marker = data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE))
    return not has_marker and data.count(b"\x00") / len(data) > MAX_CONTROL_SHARE
