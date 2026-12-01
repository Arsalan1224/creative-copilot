import pytest

from app.resources.ingestion.errors import IngestionError, TimeLimitReached
from app.resources.ingestion.extractor import PDF, clean, extract
from tests.helpers import encrypt, make_pdf

TEXT = "text/plain"


def test_pdf_lines_know_their_page():
    result = extract(make_pdf("First page", "Second page"), PDF)
    assert [(line.text, line.location) for line in result.lines] == [
        ("First page", 1),
        ("Second page", 2),
    ]
    assert result.page_count == 2
    assert result.warning is None


def test_pages_without_text_are_reported():
    result = extract(make_pdf("Hello", "", "World", ""), PDF)
    assert result.warning == "2 of 4 pages had no readable text (page 2, 4)."
    assert [line.location for line in result.lines] == [1, 3]


def test_a_page_that_cannot_be_read_does_not_lose_the_others(monkeypatch):
    original = "pypdf.PageObject.extract_text"
    calls = []

    def fail_first(self):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("broken page")
        return "Second"

    monkeypatch.setattr(original, fail_first)
    result = extract(make_pdf("First", "Second"), PDF)
    assert [line.text for line in result.lines] == ["Second"]
    assert "1 of 2 pages" in result.warning


def test_the_time_limit_is_not_mistaken_for_a_broken_page(monkeypatch):
    def too_slow(self):
        raise TimeLimitReached()

    monkeypatch.setattr("pypdf.PageObject.extract_text", too_slow)
    with pytest.raises(TimeLimitReached):
        extract(make_pdf("First"), PDF)


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (make_pdf("", ""), "may be a scan"),
        (encrypt(make_pdf("Secret"), "pass"), "password-protected"),
        (b"%PDF-1.7 this is not really a pdf", "damaged"),
        (make_pdf("Hello")[:200], "damaged"),
    ],
)
def test_bad_pdfs_get_their_own_message(data, message):
    with pytest.raises(IngestionError, match=message):
        extract(data, PDF)


def test_a_pdf_that_only_restricts_printing_is_readable():
    assert extract(encrypt(make_pdf("Open"), ""), PDF).lines[0].text == "Open"


def test_text_lines_know_their_number():
    result = extract(b"one\n\n  \nfour\r\nfive", TEXT)
    assert [(line.text, line.location) for line in result.lines] == [
        ("one", 1),
        ("four", 4),
        ("five", 5),
    ]
    assert result.page_count is None


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
def test_text_encodings(encoding):
    lines = extract("“Café” – 5 €".encode(encoding), TEXT).lines
    assert lines[0].text == "“Café” – 5 €"


@pytest.mark.parametrize("data", [b" \n\n\t ", b"\x00\x00"])
def test_text_without_content(data):
    with pytest.raises(IngestionError, match="no text"):
        extract(data, TEXT)


def test_characters_that_break_storage_or_search_are_removed():
    assert clean("a\x00b\x07c\ttab\r\nnew oﬃce") == "abc\ttab\nnew office"
