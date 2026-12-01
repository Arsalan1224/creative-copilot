import pytest

from app.config import Settings
from app.resources.ingestion.models import Chunk
from app.resources.retrieval import services
from app.resources.retrieval.services import format_location, search_documents
from app.resources.uploads.models import Document
from app.utils.errors import AppError
from app.utils.llm import MissingSettingError
from tests.helpers import FakeEmbeddings, provider_error

FAKE = FakeEmbeddings()


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    embeddings = FakeEmbeddings()
    monkeypatch.setattr(services, "get_embeddings", lambda: embeddings)
    monkeypatch.setattr(services, "get_settings", lambda: Settings(min_similarity=0.1))
    return embeddings


async def add(session, name: str, *texts: str, status="ready", media_type="application/pdf"):
    document = Document(
        filename=name, media_type=media_type, sha256=name, size_bytes=1, status=status
    )
    session.add(document)
    await session.flush()
    for position, text in enumerate(texts, start=1):
        session.add(
            Chunk(
                document_id=document.id,
                position=position,
                section=None,
                location_start=position,
                location_end=position,
                text=text,
                embedding=FAKE.embed_documents([text])[0],
            )
        )
    await session.flush()
    return document.id


async def test_the_best_passage_comes_first_with_its_source(session):
    await add(session, "guide.pdf", "Colours are marigold and ink", "Write hooks in sentence case")
    result = await search_documents(session, "hooks in sentence case")
    first = result.passages[0]
    assert (first.filename, first.location) == ("guide.pdf", "page 2")
    assert first.similarity == result.best_similarity


async def test_exact_words_are_found_when_the_meaning_is_not_close(session, monkeypatch):
    """The keyword half: an ad id means nothing to an embedding."""
    texts = [f"hooks and tone and colour number {n}" for n in range(30)]
    await add(session, "notes.pdf", *texts, "AD-0012 was paused for a long list of other reasons")

    def no_meaning(_text):
        return [1.0] * 768

    monkeypatch.setattr(FakeEmbeddings, "_vector", lambda self, text: no_meaning(text))
    result = await search_documents(session, "what happened to AD-0012", limit=1)
    assert "AD-0012" in result.passages[0].text


async def test_unrelated_passages_are_dropped(session):
    await add(session, "guide.pdf", "Write hooks in sentence case")
    result = await search_documents(session, "zebra")
    assert result.passages == []
    assert result.best_similarity is not None


async def test_the_search_can_be_limited_to_some_documents(session):
    first = await add(session, "a.pdf", "hooks in sentence case")
    await add(session, "b.pdf", "hooks in capital letters")
    result = await search_documents(session, "hooks", document_ids=[first])
    assert {p.filename for p in result.passages} == {"a.pdf"}
    assert (await search_documents(session, "hooks", document_ids=[])).passages == []
    assert len((await search_documents(session, "hooks")).passages) == 2


@pytest.mark.parametrize("status", ["queued", "processing", "failed"])
async def test_only_ready_documents_are_searched(session, status):
    await add(session, "a.pdf", "hooks", status=status)
    result = await search_documents(session, "hooks")
    assert (result.passages, result.best_similarity) == ([], None)


async def test_the_limit(session):
    await add(session, "a.pdf", *[f"hooks number {n}" for n in range(10)])
    assert len((await search_documents(session, "hooks", limit=3)).passages) == 3


@pytest.mark.parametrize("query", ["the and of", "", "!!!", "'; DROP TABLE chunks; --"])
async def test_odd_queries_do_not_break_the_search(session, query):
    await add(session, "a.pdf", "hooks")
    await search_documents(session, query)


@pytest.mark.parametrize(
    ("error", "message"),
    [
        (provider_error(429, "RequestsPerDay"), "daily limit"),
        (provider_error(503), "busy"),
        (provider_error(403), "API key"),
    ],
)
async def test_provider_failures_have_their_own_message(session, fake, error, message):
    fake.errors = [error]
    with pytest.raises(AppError, match=message):
        await search_documents(session, "hooks")


async def test_a_missing_key_is_named(session, monkeypatch):
    def no_key():
        raise MissingSettingError("Not set in .env: GEMINI_API_KEY")

    monkeypatch.setattr(services, "get_embeddings", no_key)
    with pytest.raises(AppError, match="GEMINI_API_KEY"):
        await search_documents(session, "hooks")


@pytest.mark.parametrize(
    ("media_type", "start", "end", "expected"),
    [
        ("application/pdf", 3, 3, "page 3"),
        ("application/pdf", 3, 4, "pages 3–4"),
        ("text/plain", 12, 20, "lines 12–20"),
    ],
)
def test_locations(media_type, start, end, expected):
    assert format_location(media_type, start, end) == expected
