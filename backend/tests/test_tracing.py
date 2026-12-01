"""What ends up in the traces. They are kept in memory here, nothing is sent."""

import asyncio
import json
from uuid import UUID

import pytest
from langfuse import Langfuse
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.resources.chat import turns
from app.resources.chat.models import Conversation, ConversationDocument
from app.resources.ingestion import embedder, jobs, pipeline
from app.resources.ingestion.pipeline import process_document
from app.resources.uploads.models import Document
from app.utils import langfuse_client
from app.utils.db.postgres import get_sync_engine
from app.utils.langfuse_client import observe
from tests.helpers import FakeEmbeddings, provider_error
from tests.test_chat import (  # noqa: F401  (fixtures)
    RANK,
    SEARCH,
    add_guide,
    ask,
    chat,
    client,
    history,
    model,
    say,
    start,
)
from tests.test_ingestion import add_document


class Step:
    def __init__(self, span) -> None:
        self.name = span.name
        self.id = span.context.span_id
        self.trace_id = format(span.context.trace_id, "032x")
        self.parent_id = span.parent.span_id if span.parent else None
        self._attributes = span.attributes

    def __getitem__(self, key: str):
        value = self._attributes.get(key) or self._attributes.get(f"langfuse.observation.{key}")
        try:
            return json.loads(value) if isinstance(value, str) else value
        except ValueError:
            return value


class Traces:
    def __init__(self, langfuse: Langfuse, exporter: InMemorySpanExporter) -> None:
        self._langfuse, self._exporter = langfuse, exporter

    def steps(self, name: str | None = None) -> list[Step]:
        self._langfuse.flush()
        steps = [Step(span) for span in self._exporter.get_finished_spans()]
        return [step for step in steps if name in (None, step.name)]

    def one(self, name: str) -> Step:
        (step,) = self.steps(name)
        return step

    def parent(self, step: Step) -> str | None:
        return next((s.name for s in self.steps() if s.id == step.parent_id), None)


@pytest.fixture(scope="session")
def memory():
    exporter = InMemorySpanExporter()
    langfuse = Langfuse(
        public_key="pk-test",
        secret_key="sk-test",
        base_url="http://127.0.0.1:9",
        span_exporter=exporter,
        tracer_provider=TracerProvider(),
    )
    yield Traces(langfuse, exporter), langfuse
    langfuse.shutdown()


@pytest.fixture
def traces(memory, monkeypatch) -> Traces:
    traces, langfuse = memory
    traces.steps()
    traces._exporter.clear()
    monkeypatch.setattr(langfuse_client, "get_langfuse", lambda: langfuse)
    return traces


@pytest.fixture
def traced(model, traces, monkeypatch):  # noqa: F811
    monkeypatch.setattr(turns, "get_langfuse", langfuse_client.get_langfuse)
    return model


# --- Chat turns -------------------------------------------------------------------------------


async def test_the_root_of_a_turn_is_the_question_and_the_answer(
    client,  # noqa: F811
    chat,  # noqa: F811
    traced,
    traces,
):
    traced.replies = [say("Hello there.")]
    await ask(client, chat, "Who are you?")
    turn = (await history(client, chat))[0]
    root = traces.one("chat_turn")
    assert (root["type"], traces.parent(root)) == ("agent", None)
    assert root["input"] == "Who are you?"
    assert root["output"].strip() == "Hello there."
    assert root["session.id"] == chat
    assert root.trace_id == turn["trace_id"]
    assert traces.parent(traces.one("run_agent")) == "chat_turn"
    assert {step.trace_id for step in traces.steps()} == {root.trace_id}
    assert all(step["session.id"] == chat for step in traces.steps())


async def test_search_steps_are_inside_their_tool(client, chat, traced, traces):  # noqa: F811
    await add_guide(chat)
    # Both tools run at the same time.
    traced.replies = [say("", RANK, SEARCH), say("Done.")]
    await ask(client, chat)
    embed, find = traces.one("embed_query"), traces.one("find_passages")
    assert (embed["type"], traces.parent(embed)) == ("embedding", "search_documents")
    assert (find["type"], traces.parent(find)) == ("retriever", "search_documents")
    assert traces.parent(traces.one("rank_ads")) == traces.parent(traces.one("search_documents"))
    assert embed["usage_details"]["input"] > 0
    assert embed["cost_details"]["input"] > 0
    (passage,) = find["output"]
    assert passage["returned"] is True
    assert 0 < passage["similarity"] <= 1


async def test_dropped_passages_are_shown(client, chat, traced, traces, monkeypatch):  # noqa: F811
    from app.resources.retrieval import services as retrieval

    await add_guide(chat)
    monkeypatch.setattr(retrieval, "get_settings", lambda: Settings(min_similarity=0.99))
    traced.replies = [say("", SEARCH), say("Not covered.")]
    await ask(client, chat)
    (passage,) = traces.one("find_passages")["output"]
    assert passage["returned"] is False


async def test_made_up_citations_are_recorded(client, chat, traced, traces):  # noqa: F811
    traced.replies = [say("It is so [S9: made up words].")]
    await ask(client, chat)
    rejected = traces.one("chat_turn")["langfuse.observation.metadata.rejected_citations"]
    assert rejected == ["S9: there is no such source"]


async def test_a_failed_turn_says_why(client, chat, traced, traces):  # noqa: F811
    traced.replies = [provider_error(429, "quotaId: GenerateRequestsPerDayPerProjectPerModel")]
    await ask(client, chat, "Hi")
    root = traces.one("chat_turn")
    assert root["level"] == "ERROR"
    assert "GoogleGenerativeAIError" in root["status_message"]
    assert "429" in root["status_message"]  # the cause, not only the wrapper
    assert root["input"] == "Hi"


async def test_a_turn_that_takes_too_long_is_an_error(
    client,  # noqa: F811
    chat,  # noqa: F811
    traced,
    traces,
    monkeypatch,
):
    monkeypatch.setattr(turns, "TURN_LIMIT_S", 0.2)
    traced.replies = [lambda: asyncio.sleep(5)]
    await ask(client, chat)
    root = traces.one("chat_turn")
    assert root["level"] == "ERROR"
    assert "TimeoutError" in root["status_message"]


async def test_a_stopped_turn_is_a_warning(client, chat, traced, traces):  # noqa: F811
    traced.replies = [lambda: asyncio.sleep(5)]
    turn = await start(client, chat)
    await asyncio.sleep(0.2)
    turn.stop()
    await turn.wait()
    root = traces.one("chat_turn")
    assert (root["level"], root["status_message"]) == ("WARNING", "Stopped before it was finished")


async def test_a_turn_joins_the_trace_it_is_run_in(client, chat, traced, traces):  # noqa: F811
    traced.replies = [say("Hello.")]
    with observe("evaluation") as outer:
        turn = await start(client, chat)
        await turn.wait()
    assert turn.trace_id == outer.trace_id
    assert traces.parent(traces.one("chat_turn")) == "evaluation"


async def test_on_vercel_traces_are_sent_before_the_response_ends(
    client,  # noqa: F811
    chat,  # noqa: F811
    traced,
    traces,
    monkeypatch,
):
    sent = []
    monkeypatch.setattr(turns, "get_settings", lambda: Settings(vercel=True))
    monkeypatch.setattr(turns, "flush", lambda: sent.append(True))
    traced.replies = [say("Hello.")]
    events = await ask(client, chat)
    assert events[-1][0] == "done"
    assert sent == [True]


# --- Uploads ----------------------------------------------------------------------------------


@pytest.fixture
def fake_embeddings(monkeypatch):
    fake = FakeEmbeddings()
    monkeypatch.setattr(embedder, "get_embeddings", lambda: fake)
    monkeypatch.setattr(embedder.time, "sleep", lambda _: None)
    return fake


def put_in_chat(document_id: UUID) -> str:
    with Session(get_sync_engine()) as session, session.begin():
        conversation = Conversation()
        session.add(conversation)
        session.flush()
        link = {"conversation_id": conversation.id, "document_id": document_id}
        session.add(ConversationDocument(**link, filename="guide.pdf"))
        return str(conversation.id)


def test_an_upload_is_traced_step_by_step(db, fake_embeddings, traces):
    document_id = add_document()
    conversation_id = put_in_chat(document_id)
    process_document(document_id)
    root = traces.one("ingest_document")
    assert root.parent_id is None
    assert root["input"] == {"file": "guide.pdf"}
    assert root["output"]["status"] == "ready"
    children = [step.name for step in traces.steps() if step.parent_id == root.id]
    assert children == ["extract_text", "split_into_chunks", "embed_chunks", "save_chunks"]
    embed = traces.one("embed_chunks")
    assert embed["type"] == "embedding"
    assert embed["cost_details"]["input"] > 0
    assert all(step["session.id"] == conversation_id for step in traces.steps())


def test_a_failed_upload_says_why(db, fake_embeddings, traces):
    fake_embeddings.errors = [provider_error(403, "key refused")]
    process_document(add_document())
    for step in (traces.one("ingest_document"), traces.one("embed_chunks")):
        assert step["level"] == "ERROR"
        assert "GEMINI_API_KEY" in step["status_message"]
        assert "key refused" in step["status_message"]


def test_waiting_for_a_busy_service_is_shown(db, fake_embeddings, traces):
    fake_embeddings.errors = [provider_error(503)]
    process_document(add_document())
    step = traces.one("embed_chunks")
    assert step["level"] == "WARNING"
    assert step["status_message"].startswith("Waited 5 s")
    assert traces.one("ingest_document")["level"] is None


@pytest.mark.parametrize("recovered", [True, False])
def test_a_file_that_keeps_crashing_leaves_a_trace(db, traces, recovered):
    document_id = add_document(age_s=60, status="processing", attempts=3)
    conversation_id = put_in_chat(document_id)
    if recovered:
        jobs.recover_unfinished(lambda _: None)
    else:
        process_document(document_id)
    root = traces.one("ingest_document")
    assert (root["level"], root["status_message"]) == ("ERROR", jobs.CRASHED)
    assert root["session.id"] == conversation_id


def test_nothing_to_do_leaves_no_trace(db, fake_embeddings, traces):
    document_id = add_document()
    with Session(get_sync_engine()) as session, session.begin():
        session.execute(update(Document).values(status="ready"))
    process_document(document_id)
    assert traces.steps() == []


# --- Langfuse itself --------------------------------------------------------------------------


def test_an_unreachable_langfuse_breaks_nothing(db, fake_embeddings, monkeypatch):
    class Broken:
        def flush(self):
            raise ConnectionError("no network")

    monkeypatch.setattr(langfuse_client, "get_langfuse", Broken)
    langfuse_client.flush()


def test_without_keys_steps_do_nothing(db, fake_embeddings, monkeypatch):
    monkeypatch.setattr(langfuse_client, "get_langfuse", lambda: None)
    document_id = add_document()
    pipeline.process_document(document_id)
    with Session(get_sync_engine()) as session:
        status = session.scalar(select(Document.status).where(Document.id == document_id))
    assert status == "ready"


def test_the_cause_of_an_error_is_described():
    try:
        try:
            raise ValueError("the real reason")
        except ValueError as error:
            raise RuntimeError("wrapped") from error
    except RuntimeError as error:
        assert langfuse_client.describe(error) == (
            "RuntimeError: wrapped <- ValueError: the real reason"
        )
