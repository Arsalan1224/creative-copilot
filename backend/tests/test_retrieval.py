from uuid import uuid4

import pytest

from app.config import Settings
from app.resources.chat.models import Conversation, ConversationDocument
from app.resources.ingestion.models import Chunk
from app.resources.retrieval import services
from app.resources.retrieval.services import format_location, get_source, search_documents
from app.resources.uploads.models import Document
from app.utils.errors import AppError
from app.utils.llm import MissingSettingError
from tests.helpers import FakeEmbeddings, provider_error

FAKE = FakeEmbeddings()
CHAT, OTHER_CHAT = uuid4(), uuid4()


@pytest.fixture(autouse=True)
def fake(monkeypatch):
    embeddings = FakeEmbeddings()
    monkeypatch.setattr(services, "get_embeddings", lambda: embeddings)
    monkeypatch.setattr(services, "get_settings", lambda: Settings(min_similarity=0.1))
    return embeddings


async def search(session, query, chat=CHAT, **options):
    return await search_documents(session, chat, query, **options)


async def add(
    session, name: str, *texts: str, status="ready", media_type="application/pdf", chat=CHAT
):
    await session.merge(Conversation(id=chat))
    document = Document(
        filename=name,
        media_type=media_type,
        sha256=name,
        size_bytes=1,
        status=status,
        chunk_count=len(texts),
    )
    session.add(document)
    await session.flush()
    session.add(ConversationDocument(conversation_id=chat, document_id=document.id, filename=name))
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
    result = await search(session, "hooks in sentence case")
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
    result = await search(session, "what happened to AD-0012", limit=1)
    assert "AD-0012" in result.passages[0].text


async def test_unrelated_passages_are_dropped(session):
    await add(session, "guide.pdf", "Write hooks in sentence case")
    result = await search(session, "zebra")
    assert result.passages == []
    assert result.best_similarity is not None


async def test_a_chat_searches_only_its_own_files(session):
    """Two chats, two files: neither finds the other's."""
    await add(session, "a.pdf", "hooks in sentence case")
    await add(session, "b.pdf", "hooks in capital letters", chat=OTHER_CHAT)
    for chat, name in ((CHAT, "a.pdf"), (OTHER_CHAT, "b.pdf")):
        result = await search(session, "hooks", chat)
        assert {p.filename for p in result.passages} == {name}
    assert (await search(session, "hooks", uuid4())).passages == []


async def test_a_source_comes_with_the_text_around_it(session):
    """Chunks share lines; the repeated ones appear once."""
    await add(session, "a.pdf", "one\ntwo", "two\nthree\nfour", "four\nfive")
    chunk = (await search(session, "three")).passages[0]
    source = await get_source(session, CHAT, chunk.chunk_id)
    assert (source.before, source.text, source.after) == ("one", "two\nthree\nfour", "five")
    assert (source.filename, source.location) == ("a.pdf", "page 2")


async def test_a_source_of_another_chat_cant_be_opened(session):
    await add(session, "a.pdf", "hooks")
    await add(session, "b.pdf", "other", chat=OTHER_CHAT)
    chunk = (await search(session, "hooks")).passages[0]
    with pytest.raises(AppError, match="no such source"):
        await get_source(session, OTHER_CHAT, chunk.chunk_id)


@pytest.mark.parametrize("status", ["queued", "processing", "failed"])
async def test_only_ready_documents_are_searched(session, status):
    await add(session, "a.pdf", "hooks", status=status)
    result = await search(session, "hooks")
    assert (result.passages, result.best_similarity) == ([], None)


async def test_the_limit(session):
    await add(session, "a.pdf", *[f"hooks number {n}" for n in range(10)])
    assert len((await search(session, "hooks", limit=3)).passages) == 3


@pytest.mark.parametrize("query", ["the and of", "", "!!!", "'; DROP TABLE chunks; --"])
async def test_odd_queries_do_not_break_the_search(session, query):
    await add(session, "a.pdf", "hooks")
    await search(session, query)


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
        await search(session, "hooks")


async def test_a_missing_key_is_named(session, monkeypatch):
    def no_key():
        raise MissingSettingError("Not set in .env: GEMINI_API_KEY")

    monkeypatch.setattr(services, "get_embeddings", no_key)
    with pytest.raises(AppError, match="GEMINI_API_KEY"):
        await search(session, "hooks")


@pytest.mark.parametrize(
    ("media_type", "start", "end", "expected"),
    [
        ("application/pdf", 3, 3, "page 3"),
        ("application/pdf", 3, 4, "pages 3–4"),
        ("text/plain", 12, 20, "lines 12–20"),
        ("video/mp4", 5, 10, "00:05–00:10"),
        ("video/quicktime", 75, 75, "01:15"),
    ],
)
def test_locations(media_type, start, end, expected):
    assert format_location(media_type, start, end) == expected
