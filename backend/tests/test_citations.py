from uuid import uuid4

import pytest

from app.resources.engine.citations import CitationFilter, Sources, find_quote
from app.resources.retrieval.schemas import Passage

TEXT = 'Write hooks in sentence case.\nAvoid "Buy now" and “Hurry”.'


def passage(text: str = TEXT) -> Passage:
    return Passage(
        chunk_id=uuid4(),
        document_id=uuid4(),
        filename="guide.pdf",
        location="page 2",
        section="Hooks",
        similarity=0.8,
        text=text,
    )


@pytest.fixture
def sources() -> Sources:
    sources = Sources()
    sources.add(passage())
    sources.add(passage("Keep it short."))
    return sources


def run(sources: Sources, text: str, size: int) -> tuple[str, list]:
    cleaner = CitationFilter(sources)
    pieces = [text[i : i + size] for i in range(0, len(text), size)]
    return "".join(map(cleaner.feed, pieces)) + cleaner.flush(), cleaner.citations


@pytest.mark.parametrize("size", [1, 3, 1000])
@pytest.mark.parametrize(
    ("text", "shown", "quotes"),
    [
        ("A [S1: Write hooks] b.", "A [S1] b.", {"S1": ["Write hooks"]}),
        ("A [S1] b.", "A [S1] b.", {"S1": []}),
        ("A [S1, S2].", "A [S1][S2].", {"S1": [], "S2": []}),
        (
            "A [S1: Write hooks; S2: short].",
            "A [S1][S2].",
            {"S1": ["Write hooks"], "S2": ["short"]},
        ),
        # numbered in reading order, one number per quote
        (
            "A [S2: short] b [S1: Write hooks] c [S2: short] d [S2: Keep].",
            "A [S1] b [S2] c [S1] d [S3].",
            {"S1": ["short"], "S2": ["Write hooks"], "S3": ["Keep"]},
        ),
        # made up: an id, and a quote
        ("A [S9: Write hooks] b.", "A  b.", {}),
        ("A [S1: Discounts are fine] b.", "A [S1] b.", {"S1": []}),
        # not citations
        ("A [link](http://x) [Sale] [ ] b[", "A [link](http://x) [Sale] [ ] b[", {}),
        # cut off at the end
        ("A [S1: Write ho", "A [S1]", {"S1": ["Write ho"]}),
    ],
)
def test_citations_are_cleaned_while_streaming(sources, text, shown, quotes, size):
    result, citations = run(sources, text, size)
    assert result == shown
    assert {c["id"]: c["quotes"] for c in citations} == quotes


def test_text_is_not_held_back_outside_a_bracket(sources):
    cleaner = CitationFilter(sources)
    assert cleaner.feed("Hello") == "Hello"
    assert cleaner.feed(" [S1: Wri") == " "
    assert cleaner.feed("te] ok") == "[S1] ok"


def test_a_bracket_that_never_closes_is_let_go(sources):
    text = "[S1: " + "x" * 2000 + " end"
    cleaner = CitationFilter(sources)
    assert cleaner.feed(text).endswith("end")


@pytest.mark.parametrize(
    ("quote", "found"),
    [
        ("sentence case. Avoid", "sentence case.\nAvoid"),
        ("write  hooks", "Write hooks"),
        ('Avoid "Buy now" and "Hurry".', 'Avoid "Buy now" and “Hurry”.'),
        ('"Write hooks"', "Write hooks"),
        # the full stop on the other side of the quote mark
        ('Avoid "Buy now" and "Hurry."', 'Avoid "Buy now" and “Hurry”.'),
        ("something else", None),
        ("", None),
        ('""', None),
        (".", None),
    ],
)
def test_a_quote_must_appear_in_the_passage(quote, found):
    assert find_quote(quote, TEXT) == found


def test_the_same_passage_keeps_its_number():
    sources, same = Sources(), passage()
    assert [sources.add(p)["id"] for p in (same, passage(), same)] == ["S1", "S2", "S1"]
