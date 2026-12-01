from pathlib import Path

from app.resources.ingestion.chunker import MAX_CHARS, OVERLAP_CHARS, chunk_lines
from app.resources.ingestion.extractor import PDF, Line, extract
from scripts.make_sample_docs import make_brand_guide


def lines(*texts: str, page: int = 1) -> list[Line]:
    return [Line(text, page) for text in texts]


FILLER = "This sentence is here to make the section long enough to stand alone."


def test_chunks_keep_their_pages_and_sections():
    chunks = chunk_lines(
        lines("1. Voice", *[FILLER] * 4, page=1) + lines("2. Hooks", *[FILLER] * 4, page=2)
    )
    assert [(c.section, c.location_start, c.location_end) for c in chunks] == [
        ("1. Voice", 1, 1),
        ("2. Hooks", 2, 2),
    ]


def test_a_section_over_two_pages_covers_both():
    chunks = chunk_lines(lines("1. Voice", FILLER, page=3) + lines(FILLER, page=4))
    assert (chunks[0].location_start, chunks[0].location_end) == (3, 4)


def test_short_sections_share_a_chunk_that_names_them_all():
    chunks = chunk_lines(lines("AUDIENCE", "Families", "KEY MESSAGE", "Be ready"))
    assert len(chunks) == 1
    assert chunks[0].section == "AUDIENCE, KEY MESSAGE"


def test_long_text_is_cut_with_an_overlap_and_nothing_is_lost():
    sentences = [f"Sentence number {n} talks about something." for n in range(200)]
    chunks = chunk_lines(lines(*sentences))
    assert len(chunks) > 2
    assert all(len(c.text) <= MAX_CHARS for c in chunks)
    joined = "\n".join(c.text for c in chunks)
    assert all(sentence in joined for sentence in sentences)
    for first, second in zip(chunks, chunks[1:], strict=False):
        assert second.text.splitlines()[0] in first.text


def test_one_very_long_line_is_split():
    text = "A sentence that repeats itself. " * 400
    chunks = chunk_lines(lines(text))
    assert all(len(c.text) <= MAX_CHARS for c in chunks)
    assert len(chunks) >= len(text) // MAX_CHARS


def test_text_without_spaces_is_split():
    chunks = chunk_lines(lines("x" * (MAX_CHARS * 2)))
    assert all(len(c.text) <= MAX_CHARS + OVERLAP_CHARS for c in chunks)
    assert len(chunks) >= 2


def test_markdown_headings():
    chunks = chunk_lines(lines("## Hook rules ##", FILLER))
    assert chunks[0].section == "Hook rules"


def test_sentences_and_list_items_are_not_headings():
    texts = ["3 ads ran in May.", "STOP SCROLLING!", "1. Keep hooks short, and calm", "- An item"]
    assert chunk_lines(lines(*texts))[0].section is None


def test_the_section_is_embedded_with_text_from_its_middle():
    chunks = chunk_lines(lines("1. Voice", *[f"{FILLER} {n}" for n in range(60)]))
    assert "1. Voice" not in chunks[1].text
    assert chunks[1].text_to_embed.startswith("1. Voice\n")
    assert chunks[0].text_to_embed == chunks[0].text


def test_nothing_gives_no_chunks():
    assert chunk_lines([]) == []


def test_the_sample_guide_is_cut_into_its_sections(tmp_path: Path):
    make_brand_guide(tmp_path / "guide.pdf")
    extraction = extract((tmp_path / "guide.pdf").read_bytes(), PDF)
    chunks = chunk_lines(extraction.lines)
    hooks = next(c for c in chunks if c.section == "3. Hook rules")
    assert hooks.location_start == hooks.location_end == 2
    assert "H1." in hooks.text
    assert "discount" not in " ".join(c.text for c in chunks).lower()
