import time

import pytest

from app.config import Settings
from app.resources.ingestion import embedder
from app.resources.ingestion.errors import (
    IngestionError,
    TimeLimitReached,
    TransientIngestionError,
)
from app.utils.llm import MissingSettingError
from app.utils.llm_errors import LLMProblem, classify
from tests.helpers import FakeEmbeddings, provider_error

DAILY = "quotaId: EmbedContentRequestsPerDayPerProjectPerModel-FreeTier"
MINUTE = "quotaId: EmbedContentRequestsPerMinutePerProjectPerModel-FreeTier"


@pytest.mark.parametrize(
    ("error", "problem"),
    [
        (provider_error(429, MINUTE), LLMProblem.BUSY),
        (provider_error(429, DAILY), LLMProblem.DAILY_QUOTA),
        (provider_error(503), LLMProblem.BUSY),
        (provider_error(400), LLMProblem.REJECTED),
        (provider_error(403), LLMProblem.REJECTED),
        (provider_error(404), LLMProblem.REJECTED),
        (TimeoutError(), LLMProblem.BUSY),
    ],
)
def test_provider_errors_are_sorted(error, problem):
    assert classify(error) is problem


@pytest.fixture
def run(monkeypatch):
    waits = []
    monkeypatch.setattr(embedder.time, "sleep", waits.append)
    monkeypatch.setattr(embedder, "get_settings", lambda: Settings(embedding_dim=768))

    def _run(fake: FakeEmbeddings, texts=("a", "b"), seconds=200):
        monkeypatch.setattr(embedder, "get_embeddings", lambda: fake)
        return embedder.embed_texts(list(texts), time.monotonic() + seconds), waits

    return _run


def test_it_embeds_in_batches(run):
    fake = FakeEmbeddings()
    vectors, waits = run(fake, [f"text {n}" for n in range(45)])
    assert len(vectors) == 45
    assert fake.calls == 3
    assert waits == []


def test_a_busy_service_is_waited_for(run):
    fake = FakeEmbeddings([provider_error(429, MINUTE), provider_error(503)])
    vectors, waits = run(fake)
    assert len(vectors) == 2
    assert waits == [5, 15]


def test_it_gives_up_when_the_service_stays_busy(run):
    with pytest.raises(TransientIngestionError, match="too busy"):
        run(FakeEmbeddings([provider_error(503) for _ in range(10)]))


def test_it_does_not_wait_past_the_deadline(run):
    fake = FakeEmbeddings([provider_error(503)])
    with pytest.raises(TransientIngestionError):
        run(fake, seconds=2)
    assert fake.calls == 1


@pytest.mark.parametrize(
    ("error", "message"),
    [(provider_error(429, DAILY), "daily limit"), (provider_error(403), "GEMINI_API_KEY")],
)
def test_failures_that_waiting_cannot_fix(run, error, message):
    fake = FakeEmbeddings([error])
    with pytest.raises(IngestionError, match=message):
        run(fake)
    assert fake.calls == 1


def test_the_time_limit_passes_through(run):
    with pytest.raises(TimeLimitReached):
        run(FakeEmbeddings([TimeLimitReached()]))


def test_vectors_of_the_wrong_size_are_refused(run, monkeypatch):
    monkeypatch.setattr(embedder, "get_settings", lambda: Settings(embedding_dim=1024))
    with pytest.raises(IngestionError, match="EMBEDDING_DIM is 1024"):
        run(FakeEmbeddings())


def test_a_missing_key_is_named(monkeypatch):
    def no_key():
        raise MissingSettingError("Not set in .env: GEMINI_API_KEY")

    monkeypatch.setattr(embedder, "get_embeddings", no_key)
    with pytest.raises(IngestionError, match="GEMINI_API_KEY"):
        embedder.embed_texts(["a"], time.monotonic() + 10)


def test_progress_is_reported_per_batch(monkeypatch):
    monkeypatch.setattr(embedder, "get_embeddings", FakeEmbeddings)
    seen: list[int] = []
    embedder.embed_texts(["text"] * 45, time.monotonic() + 10, seen.append)
    assert seen == [0, 20, 40]
