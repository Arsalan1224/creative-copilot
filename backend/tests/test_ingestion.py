"""Processing a document against a real Postgres: every path ends in ready or failed."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.config import Settings
from app.resources.ingestion import embedder, jobs, pipeline
from app.resources.ingestion.errors import (
    DocumentRemoved,
    TimeLimitReached,
    TransientIngestionError,
)
from app.resources.ingestion.models import Chunk
from app.resources.ingestion.pipeline import process_document
from app.resources.uploads.models import Document, DocumentBlob
from app.utils.db.postgres import get_sync_engine
from scripts import check_embedding_dim
from tests.helpers import FakeEmbeddings, make_pdf, provider_error

PDF_DATA = make_pdf("1. Hooks\nWrite hooks in sentence case.", "2. Claims\nNever exaggerate.")


@pytest.fixture(autouse=True)
def fake_embeddings(monkeypatch):
    fake = FakeEmbeddings()
    monkeypatch.setattr(embedder, "get_embeddings", lambda: fake)
    monkeypatch.setattr(embedder.time, "sleep", lambda _: None)
    return fake


def add_document(data=PDF_DATA, media_type="application/pdf", age_s=0, **values) -> UUID:
    document_id = uuid4()
    with Session(get_sync_engine()) as session, session.begin():
        session.add(
            Document(
                id=document_id,
                filename="guide.pdf",
                media_type=media_type,
                sha256=document_id.hex,
                size_bytes=len(data),
                **values,
            )
        )
        session.flush()
        session.add(DocumentBlob(document_id=document_id, data=data))
        session.flush()
        age = func.make_interval(0, 0, 0, 0, 0, 0, age_s)
        session.execute(
            update(Document).where(Document.id == document_id).values(updated_at=func.now() - age)
        )
    return document_id


def load(document_id: UUID) -> Document:
    with Session(get_sync_engine(), expire_on_commit=False) as session:
        return session.get_one(Document, document_id)


def chunk_count(document_id: UUID) -> int:
    with Session(get_sync_engine()) as session:
        query = select(func.count()).select_from(Chunk).where(Chunk.document_id == document_id)
        return session.scalar(query)


def test_a_document_becomes_ready(db):
    document_id = add_document()
    process_document(document_id)
    document = load(document_id)
    assert (document.status, document.stage, document.error) == ("ready", None, None)
    assert document.page_count == 2
    assert document.chunk_count == chunk_count(document_id) > 0


def test_running_twice_leaves_one_set_of_chunks(db):
    document_id = add_document()
    process_document(document_id)
    before = chunk_count(document_id)
    with Session(get_sync_engine()) as session, session.begin():
        session.execute(update(Document).values(status="queued", attempts=0))
    process_document(document_id)
    assert chunk_count(document_id) == before


def test_a_duplicate_message_for_a_finished_document_does_nothing(db, fake_embeddings):
    document_id = add_document()
    process_document(document_id)
    process_document(document_id)
    assert fake_embeddings.calls == 1
    assert load(document_id).attempts == 1


def test_only_one_worker_processes_a_document(db):
    document_id = add_document()
    with jobs.claim(document_id) as first, jobs.claim(document_id) as second:
        assert first is not None
        assert second is None
    assert load(document_id).attempts == 1


def test_a_document_removed_meanwhile_stops_without_more_embeddings(
    db, fake_embeddings, monkeypatch, caplog
):
    monkeypatch.setattr(embedder, "BATCH_SIZE", 1)
    document_id = add_document()
    embed, calls = fake_embeddings.embed_documents, []

    def remove_then_embed(texts):
        calls.append(texts)
        with Session(get_sync_engine()) as session, session.begin():
            session.execute(delete(Document).where(Document.id == document_id))
        return embed(texts)

    monkeypatch.setattr(fake_embeddings, "embed_documents", remove_then_embed)
    process_document(document_id)
    assert len(calls) == 1
    assert chunk_count(document_id) == 0
    assert "unexpectedly" not in caplog.text


def test_a_document_removed_just_before_saving(db):
    with pytest.raises(DocumentRemoved):
        jobs.finish(uuid4(), [], [], page_count=1, warning=None)


def test_an_unknown_document_is_ignored(db):
    process_document(uuid4())


def test_a_file_that_cannot_be_read_fails_with_its_reason(db):
    document_id = add_document(data=make_pdf(""))
    process_document(document_id)
    document = load(document_id)
    assert document.status == "failed"
    assert "scan" in document.error


def test_a_file_that_crashes_the_worker_is_tried_three_times(db, monkeypatch):
    class WorkerDied(BaseException):
        """Like a killed process: no handler of ours runs."""

    def die(*_):
        raise WorkerDied

    monkeypatch.setattr(pipeline, "extract", die)
    document_id = add_document()
    for attempt in (1, 2, 3):
        with pytest.raises(WorkerDied):
            process_document(document_id)
        document = load(document_id)
        assert (document.status, document.attempts) == ("processing", attempt)
    process_document(document_id)
    document = load(document_id)
    assert document.status == "failed"
    assert document.error == jobs.CRASHED


def test_a_busy_service_queues_the_document_again_then_fails(db, fake_embeddings):
    fake_embeddings.errors = [provider_error(503) for _ in range(100)]
    document_id = add_document()
    for _ in range(2):
        with pytest.raises(TransientIngestionError):
            process_document(document_id)
        assert load(document_id).status == "queued"
    process_document(document_id)
    document = load(document_id)
    assert document.status == "failed"
    assert "too busy" in document.error


def test_the_daily_quota_fails_at_once(db, fake_embeddings):
    fake_embeddings.errors = [provider_error(429, "RequestsPerDay")]
    document_id = add_document()
    process_document(document_id)
    document = load(document_id)
    assert (document.status, document.attempts) == ("failed", 1)
    assert "daily limit" in document.error


def test_a_slow_document_fails_with_its_reason(db, monkeypatch):
    def too_slow(*_):
        raise TimeLimitReached

    monkeypatch.setattr(pipeline, "extract", too_slow)
    document_id = add_document()
    process_document(document_id)
    assert load(document_id).error == "Processing this file took too long."


def test_a_lost_database_connection_is_tried_again(db, monkeypatch):
    def lost(*_, **__):
        raise OperationalError("INSERT", {}, Exception("connection lost"))

    document_id = add_document()
    monkeypatch.setattr(jobs, "finish", lost)
    with pytest.raises(TransientIngestionError):
        process_document(document_id)
    assert load(document_id).status == "queued"


def test_a_bug_fails_without_leaking_details(db, monkeypatch):
    def bug(*_):
        raise RuntimeError("secret detail")

    monkeypatch.setattr(pipeline, "chunk_lines", bug)
    document_id = add_document()
    process_document(document_id)
    document = load(document_id)
    assert document.status == "failed"
    assert "secret" not in document.error


def test_a_document_that_is_too_long_is_refused(db, monkeypatch):
    monkeypatch.setattr(pipeline, "MAX_CHUNKS", 0)
    document_id = add_document()
    process_document(document_id)
    assert "too long" in load(document_id).error


def recover() -> list[UUID]:
    queued: list[UUID] = []
    jobs.recover_unfinished(queued.append)
    return queued


@pytest.mark.parametrize("status", ["queued", "processing"])
def test_stuck_documents_are_queued_again(db, status):
    document_id = add_document(status=status, attempts=1, age_s=600)
    assert recover() == [document_id]
    assert load(document_id).status == "queued"
    assert recover() == []  # not again until it has had time to run


@pytest.mark.parametrize("status", ["queued", "processing", "ready", "failed"])
def test_recent_documents_are_left_alone(db, status):
    add_document(status=status)
    assert recover() == []


@pytest.mark.parametrize("status", ["ready", "failed"])
def test_finished_documents_are_left_alone(db, status):
    add_document(status=status, age_s=6000)
    assert recover() == []


def test_a_document_with_a_live_worker_is_left_alone(db):
    document_id = add_document()
    with jobs.claim(document_id):
        with Session(get_sync_engine()) as session, session.begin():
            old = func.now() - func.make_interval(0, 0, 0, 0, 0, 0, 600)
            session.execute(update(Document).values(updated_at=old))
        assert recover() == []
        assert load(document_id).status == "processing"


def test_a_document_stuck_after_its_last_attempt_fails(db):
    document_id = add_document(status="processing", attempts=jobs.MAX_ATTEMPTS, age_s=600)
    assert recover() == []
    assert load(document_id).error == jobs.CRASHED


@pytest.mark.parametrize(("size", "clear"), [(768, True), (1024, False)])
def test_a_wrong_vector_size_is_explained_at_startup(db, monkeypatch, size, clear):
    monkeypatch.setattr(check_embedding_dim, "get_settings", lambda: Settings(embedding_dim=size))
    message = check_embedding_dim.problem()
    assert (message is None) == clear
    if message:
        assert "EMBEDDING_DIM is 1024" in message and "size 768" in message
