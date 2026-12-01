"""Whole turns, through the API, with a scripted model instead of Gemini."""

import asyncio
import json
from uuid import uuid4

import httpx
import psycopg
import pytest
import pytest_asyncio
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk
from langchain_core.outputs import ChatGenerationChunk
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.main import create_app
from app.resources.chat import services, turns, views
from app.resources.chat.models import ChatTurn
from app.resources.engine import agent
from app.resources.retrieval import services as retrieval
from app.resources.uploads.models import Document
from app.utils.db.postgres import get_engine
from app.utils.db.psycopg_pool import create_pool
from app.utils.llm import MissingSettingError
from scripts.seed_ads import seed
from tests.helpers import FakeEmbeddings, provider_error
from tests.test_retrieval import add

RANK = {"name": "rank_ads", "args": {"metric": "ctr"}, "id": "r1"}
SEARCH = {"name": "search_documents", "args": {"query": "hooks"}, "id": "s1"}


class ScriptedModel(BaseChatModel):
    """Plays its replies in order: a message, an error to raise, or a function to wait for."""

    replies: list = []
    seen: list = []

    @property
    def _llm_type(self) -> str:
        return "scripted"

    def bind_tools(self, tools, **_):
        return self

    def _generate(self, *_args, **_kwargs):
        raise NotImplementedError

    async def _astream(self, messages, stop=None, run_manager=None, **_):
        self.seen.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if callable(reply):
            reply = await reply()
        for word in reply.text.split(" ") if reply.text else []:
            chunk = ChatGenerationChunk(message=AIMessageChunk(word + " "))
            if run_manager:
                await run_manager.on_llm_new_token(chunk.text, chunk=chunk)
            yield chunk
        content = [b for b in reply.content if b["type"] == "reasoning"] if reply.content else []
        last = AIMessageChunk(
            content,
            tool_calls=reply.tool_calls,
            response_metadata=reply.response_metadata,
            usage_metadata={"input_tokens": 10, "output_tokens": 2, "total_tokens": 12},
            chunk_position="last",
        )
        yield ChatGenerationChunk(message=last)


def say(text: str, *calls: dict, thought: str = "", **metadata) -> AIMessage:
    content = [{"type": "text", "text": text}] if text else []
    if thought:
        content.insert(0, {"type": "reasoning", "reasoning": thought})
    return AIMessage(content, tool_calls=list(calls), response_metadata=metadata)


@pytest.fixture
def model(monkeypatch) -> ScriptedModel:
    model = ScriptedModel(replies=[], seen=[])
    monkeypatch.setattr(agent, "get_chat_model", lambda **_: model)
    monkeypatch.setattr(turns, "get_langfuse", lambda: None)
    monkeypatch.setattr(retrieval, "get_embeddings", FakeEmbeddings)
    monkeypatch.setattr(retrieval, "get_settings", lambda: Settings(min_similarity=0.1))
    return model


@pytest_asyncio.fixture
async def client(db, model):
    app = create_app()
    app.state.pool = create_pool()
    await app.state.pool.open()
    async with AsyncSession(get_engine()) as session:
        await seed(session)
        await session.commit()
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        client.pool = app.state.pool
        yield client
    if turns._tasks:
        await asyncio.wait(turns._tasks, timeout=5)
    await app.state.pool.close()
    await get_engine().dispose()


@pytest_asyncio.fixture
async def chat(client) -> str:
    return (await client.post("/conversations")).json()["id"]


async def ask(client, chat, text="Hi") -> list[tuple[str, dict]]:
    response = await client.post(f"/conversations/{chat}/messages/stream", json={"text": text})
    assert response.status_code == 200, response.text
    events = [block.split("\n") for block in response.text.strip().split("\n\n")]
    return [(name[7:], json.loads(data[6:])) for name, data in events]


async def history(client, chat) -> list[dict]:
    return (await client.get(f"/conversations/{chat}")).json()["turns"]


async def start(client, chat, text="Hi") -> turns.Turn:
    async with AsyncSession(get_engine(), expire_on_commit=False) as session:
        return await turns.start(session, client.pool, chat, text)


async def add_guide(chat, name="guide.pdf", text="Write hooks in sentence case"):
    async with AsyncSession(get_engine()) as session:
        await add(session, name, text, chat=chat)
        await session.commit()


async def test_a_turn_shows_thinking_then_tools_then_the_answer(client, chat, model):
    await add_guide(chat)
    model.replies = [
        say("", RANK, SEARCH, thought="Two sources"),
        say("Use sentence case [S1: hooks in sentence case] and [S7]."),
    ]
    events = await ask(client, chat, "Check the hooks")
    names = [name for name, _ in events]
    assert names[:4] == ["start", "thinking", "tool_start", "tool_start"]
    assert names[4:6] == ["tool_end", "tool_end"]
    assert set(names[6:-1]) == {"token"}
    assert names[-1] == "done"

    done = events[-1][1]
    assert events[0][1]["id"] == done["id"]
    assert 0 <= done["thinking_ms"] <= done["latency_ms"]
    assert done["answer"] == "".join(d["text"] for n, d in events if n == "token")
    assert done["answer"].strip() == "Use sentence case [S1] and ."
    assert done["citations"][0]["quotes"] == ["hooks in sentence case"]
    assert (done["input_tokens"], done["output_tokens"]) == (20, 4)
    assert [t["type"] for t in done["timeline"]] == ["thinking", "tool", "tool"]
    ranked, searched = sorted(done["timeline"][1:], key=lambda step: step["name"])
    assert (ranked["summary"], searched["summary"]) == ("5 ads", "1 passage from guide.pdf")
    # the numbers behind the answer are kept with it
    assert len(ranked["data"]["ads"]) == 5
    assert searched["data"] is None
    assert (ranked["files"], searched["files"]) == ([], ["guide.pdf"])
    assert await history(client, chat) == [done]

    chunk = done["citations"][0]["chunk_id"]
    source = (await client.get(f"/conversations/{chat}/sources/{chunk}")).json()
    assert source["text"] == "Write hooks in sentence case"
    other = (await client.post("/conversations")).json()["id"]
    assert (await client.get(f"/conversations/{other}/sources/{chunk}")).status_code == 404


async def test_memory_survives_a_restart(client, chat, model):
    """A new pool and agent for the second turn, as after a restart."""
    await add_guide(chat)
    model.replies = [say("", RANK, SEARCH), say("First.")]
    ranked = (await ask(client, chat))[-1][1]
    await client.pool.close()
    client.pool = client._transport.app.state.pool = create_pool()
    await client.pool.open()

    model.replies = [
        say("", {"name": "get_ads", "args": {}, "id": "g1"}),
        say("Cited again [S1: sentence case]."),
    ]
    done = (await ask(client, chat, "Of those five?"))[-1][1]
    assert done["timeline"][0]["summary"] == "5 ads"
    assert done["citations"][0]["quotes"] == ["sentence case"]
    assert [t["id"] for t in await history(client, chat)] == [ranked["id"], done["id"]]
    assert "First." in [m.text.strip() for m in model.seen[-1]]


async def test_text_before_a_tool_call_is_not_the_answer(client, chat, model):
    long = "Let me look at that for you. " * 10
    model.replies = [say("Short note.", RANK), say(long, RANK | {"id": "r2"}), say("Answer.")]
    events = await ask(client, chat)
    names = [name for name, _ in events]
    assert "token" not in names[: names.index("tool_start")]  # a short text is held back
    assert "reset" in names  # a long one was already shown, and is taken back
    assert events[-1][1]["answer"].strip() == "Answer."


async def test_a_failing_tool_does_not_end_the_turn(client, chat, model, monkeypatch):
    async def broken(*_):
        raise RuntimeError("secret")

    monkeypatch.setattr("app.resources.ads.services.rank_ads", broken)
    bad = {"name": "rank_ads", "args": {"metric": "nonsense"}, "id": "r2"}
    model.replies = [say("", RANK, bad), say("Sorry.")]
    events = await ask(client, chat)
    assert events[-1][0] == "done"
    assert [t["status"] for t in events[-1][1]["timeline"]] == ["failed", "failed"]
    assert "secret" not in str(model.seen[-1])


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (provider_error(429, "RequestsPerDay"), "llm_daily_quota"),
        (provider_error(503), "llm_busy"),
        (provider_error(403), "llm_rejected"),
        (RuntimeError("secret"), "internal_error"),
        (say(""), "empty_reply"),
        (say("", finish_reason="SAFETY"), "blocked"),
    ],
)
async def test_every_failure_has_its_own_message(client, chat, model, reply, code):
    model.replies = [reply]
    name, data = (await ask(client, chat))[-1]
    assert (name, data["code"]) == ("error", code)
    assert "secret" not in data["message"]
    saved = (await history(client, chat))[0]
    assert (saved["status"], saved["error"]) == ("error", data["message"])

    model.replies = [say("Fine now.")]
    assert (await ask(client, chat))[-1][0] == "done"


async def test_a_turn_has_a_time_limit(client, chat, model, monkeypatch):
    monkeypatch.setattr(turns, "TURN_LIMIT_S", 0.3)
    model.replies = [lambda: asyncio.sleep(60)]
    assert (await ask(client, chat))[-1][1]["code"] == "time_limit"


async def test_a_turn_has_a_step_limit(client, chat, model, monkeypatch):
    monkeypatch.setattr(turns, "STEP_LIMIT", 6)
    model.replies = [say("", RANK | {"id": f"r{n}"}) for n in range(20)]
    assert (await ask(client, chat))[-1][1]["code"] == "step_limit"
    model.replies = [say("Fine now.")]
    assert (await ask(client, chat))[-1][0] == "done"


async def test_a_dropped_connection_mid_tool_call(client, chat, model, monkeypatch):
    """The half-finished call is repaired, and the chat keeps working."""

    async def slow(*_):
        await asyncio.sleep(60)

    monkeypatch.setattr("app.resources.ads.services.rank_ads", slow)
    model.replies = [say("", RANK)]
    turn = await start(client, chat)
    stream = views._sse(turn)
    while "tool_start" not in await anext(stream):
        pass
    await stream.aclose()
    await turn.wait()
    saved = (await history(client, chat))[0]
    assert (saved["status"], saved["timeline"][0]["status"]) == ("interrupted", "stopped")

    model.replies = [say("Fine now.")]
    assert (await ask(client, chat, "Next"))[-1][0] == "done"
    call = next(i for i, m in enumerate(model.seen[-1]) if getattr(m, "tool_calls", None))
    assert model.seen[-1][call + 1].tool_call_id == "r1"


async def test_one_turn_at_a_time_per_chat(client, chat, model):
    release = asyncio.Event()

    async def wait():
        await release.wait()
        return say("First.")

    model.replies = [wait, say("Other chat.")]
    turn = await start(client, chat)
    await asyncio.sleep(0.2)
    url = f"/conversations/{chat}/messages/stream"
    second = await client.post(url, json={"text": "Second"})
    assert (second.status_code, second.json()["error"]["code"]) == (409, "still_answering")
    assert (await history(client, chat))[0]["status"] == "running"
    other = (await client.post("/conversations")).json()["id"]
    assert (await ask(client, other))[-1][0] == "done"

    release.set()
    assert (await turn.wait()).status == "done"
    model.replies = [say("Third.")]
    assert (await ask(client, chat))[-1][0] == "done"


async def test_reading_a_chat_never_blocks_a_question(client, model):
    for _ in range(5):
        chat = (await client.post("/conversations")).json()["id"]
        model.replies = [say("Hi.")]
        url = f"/conversations/{chat}"
        *_reads, asked = await asyncio.gather(
            *(client.get(url) for _ in range(10)),
            client.post(f"{url}/messages", json={"text": "Hi"}),
        )
        assert (asked.status_code, asked.json()["status"]) == (200, "done")


async def test_a_turn_of_a_dead_server_is_shown_as_interrupted(client, chat, model):
    model.replies = [say("Hi.")]
    await ask(client, chat)
    async with AsyncSession(get_engine()) as session:
        await session.execute(update(ChatTurn).values(status="running"))
        await session.commit()
    assert (await history(client, chat))[0]["status"] == "interrupted"


async def test_the_database_is_lost_mid_turn(client, chat, model, monkeypatch):
    async def lost(*_args, **_kwargs):
        raise psycopg.OperationalError("secret-host is down")

    with monkeypatch.context() as broken:
        broken.setattr("app.resources.ads.services.rank_ads", lost)
        broken.setattr(services, "finish_turn", lost)
        model.replies = [say("", RANK)]
        name, data = (await ask(client, chat))[-1]
    assert (name, data["code"]) == ("error", "database_unavailable")
    assert "secret" not in data["message"]

    model.replies = [say("Back.")]
    assert (await ask(client, chat))[-1][0] == "done"
    assert [t["status"] for t in await history(client, chat)] == ["interrupted", "done"]


async def test_an_answer_that_cant_be_saved_ends_with_an_error(client, chat, model, monkeypatch):
    async def lost(*_args, **_kwargs):
        raise psycopg.OperationalError

    monkeypatch.setattr(services, "finish_turn", lost)
    model.replies = [say("Hi.")]
    assert (await ask(client, chat))[-1][1]["code"] == "database_unavailable"
    model.replies = [say("Hi.")]
    response = await client.post(f"/conversations/{chat}/messages", json={"text": "Hi"})
    assert response.status_code == 503


@pytest.mark.parametrize(
    ("text", "code"),
    [("", "empty_message"), (" \x00\n", "empty_message"), ("x" * 4001, "message_too_long")],
)
async def test_bad_messages(client, chat, text, code):
    response = await client.post(f"/conversations/{chat}/messages/stream", json={"text": text})
    assert (response.status_code, response.json()["error"]["code"]) == (422, code)


async def test_odd_characters_are_accepted(client, chat, model):
    model.replies = [say("Hi.")]
    url = f"/conversations/{chat}/messages"
    body = b'{"text": "caf\\u00e9 \\u0000 \\ud800 \\ud83d\\ude00"}'
    response = await client.post(url, content=body, headers={"Content-Type": "application/json"})
    assert response.status_code == 200
    assert response.json()["question"] == "café   😀"


async def test_unknown_conversations(client):
    for chat, status in ((uuid4(), 404), ("not-an-id", 422)):
        assert (await client.get(f"/conversations/{chat}")).status_code == status
        url = f"/conversations/{chat}/messages/stream"
        assert (await client.post(url, json={"text": "Hi"})).status_code == status


async def test_a_missing_key_is_named_and_the_rest_works(client, chat, monkeypatch):
    def no_key(**_):
        raise MissingSettingError("Not set in .env: GEMINI_API_KEY")

    monkeypatch.setattr(agent, "get_chat_model", no_key)
    response = await client.post(f"/conversations/{chat}/messages/stream", json={"text": "Hi"})
    assert response.status_code == 503
    assert "GEMINI_API_KEY" in response.json()["error"]["message"]
    assert (await client.get(f"/conversations/{chat}")).status_code == 200


async def test_the_rate_limit(client, chat, model, monkeypatch):
    monkeypatch.setattr(services, "get_settings", lambda: Settings(chat_turns_per_minute=1))
    model.replies = [say("Hi.")]
    assert (await ask(client, chat))[-1][0] == "done"
    response = await client.post(f"/conversations/{chat}/messages/stream", json={"text": "Hi"})
    assert (response.status_code, response.json()["error"]["code"]) == (429, "too_many_messages")


async def test_the_list_shows_only_the_visitors_own_chats(client, model):
    me, someone = ({"X-Visitor-Id": str(uuid4())} for _ in range(2))
    chat = (await client.post("/conversations", headers=me)).json()["id"]
    assert (await client.get("/conversations", headers=me)).json() == []  # nothing asked yet
    model.replies = [say("Hi.")]
    await ask(client, chat, "What are the  main rules " + "x" * 100)
    (listed,) = (await client.get("/conversations", headers=me)).json()
    assert listed["id"] == chat
    assert listed["title"].startswith("What are the main rules")
    assert len(listed["title"]) == 60
    assert (await client.get("/conversations", headers=someone)).json() == []
    assert (await client.get("/conversations")).status_code == 422


@pytest.fixture
def mine() -> dict[str, str]:
    return {"X-Visitor-Id": str(uuid4())}


async def test_renaming_a_chat(client, mine):
    chat = (await client.post("/conversations", headers=mine)).json()["id"]
    url = f"/conversations/{chat}"
    renamed = await client.patch(url, json={"title": "  My \n chat\x00 "}, headers=mine)
    assert renamed.json()["title"] == "My chat"
    assert (await client.get("/conversations", headers=mine)).json()[0]["title"] == "My chat"
    empty = await client.patch(url, json={"title": "  "}, headers=mine)
    assert (empty.status_code, empty.json()["error"]["code"]) == (422, "empty_title")


async def test_only_the_own_browser_can_change_a_chat(client, mine):
    chat = (await client.post("/conversations", headers=mine)).json()["id"]
    url = f"/conversations/{chat}"
    for headers in ({}, {"X-Visitor-Id": str(uuid4())}):
        assert (await client.patch(url, json={"title": "x"}, headers=headers)).status_code == 403
        assert (await client.delete(url, headers=headers)).status_code == 403
    assert (await client.get(url)).status_code == 200


async def test_deleting_a_chat_deletes_its_turns_memory_and_unused_files(
    client, model, mine, monkeypatch
):
    monkeypatch.setattr("app.resources.uploads.services.enqueue_document", lambda _: None)
    chats = [(await client.post("/conversations", headers=mine)).json()["id"] for _ in range(2)]
    for chat, names in zip(chats, (("own.txt", "shared.txt"), ("shared.txt",)), strict=True):
        for name in names:
            file = {"file": (name, name.encode())}
            assert (await client.post(f"/conversations/{chat}/uploads", files=file)).is_success
    model.replies = [say("Hi.")]
    await ask(client, chats[0])

    url = f"/conversations/{chats[0]}"
    assert (await client.delete(url, headers=mine)).status_code == 204
    assert (await client.get(url)).status_code == 404
    assert (await client.delete(url, headers=mine)).status_code == 404
    async with AsyncSession(get_engine()) as session:
        assert list(await session.scalars(select(Document.filename))) == ["shared.txt"]
        assert await session.scalar(select(func.count()).select_from(ChatTurn)) == 0
        saved = text("SELECT count(*) FROM checkpoints WHERE thread_id = :id")
        assert await session.scalar(saved, {"id": chats[0]}) == 0
    assert len((await client.get(f"/conversations/{chats[1]}/uploads")).json()) == 1


async def test_a_chat_cant_be_deleted_while_it_answers(client, chat, model):
    release = asyncio.Event()

    async def wait():
        await release.wait()
        return say("Hi.")

    model.replies = [wait]
    turn = await start(client, chat)
    assert (await client.delete(f"/conversations/{chat}")).status_code == 409
    release.set()
    await turn.wait()
    assert (await client.delete(f"/conversations/{chat}")).status_code == 204


async def test_a_file_uploaded_while_its_last_chat_is_deleted(client, monkeypatch):
    """Whichever comes first, the second chat ends up with the file."""
    monkeypatch.setattr("app.resources.uploads.services.enqueue_document", lambda _: None)
    file = {"file": ("a.txt", b"hello")}
    for _ in range(8):
        old, new = [(await client.post("/conversations")).json()["id"] for _ in range(2)]
        await client.post(f"/conversations/{old}/uploads", files=file)
        deleted, uploaded = await asyncio.gather(
            client.delete(f"/conversations/{old}"),
            client.post(f"/conversations/{new}/uploads", files=file),
        )
        assert (deleted.status_code, uploaded.is_success) == (204, True)
        assert len((await client.get(f"/conversations/{new}/uploads")).json()) == 1
        await client.delete(f"/conversations/{new}")


async def test_deleting_a_chat_does_not_give_questions_back(client, model, monkeypatch):
    monkeypatch.setattr(services, "get_settings", lambda: Settings(chat_turns_per_minute=1))
    model.replies = [say("Hi.")]
    first, second = [(await client.post("/conversations")).json()["id"] for _ in range(2)]
    await ask(client, first)
    assert (await client.delete(f"/conversations/{first}")).status_code == 204
    response = await client.post(f"/conversations/{second}/messages", json={"text": "Hi"})
    assert response.status_code == 429


async def test_a_removed_file_is_gone_for_the_agent_too(client, chat, model):
    await add_guide(chat, "guide.pdf", "Write hooks about marmalade")
    await add_guide(chat, "other.pdf", "Use hooks with a situation")
    model.replies = [say("", SEARCH), say("Yes [S1] [S2].")]
    done = (await ask(client, chat))[-1][1]
    guide = next(c for c in done["citations"] if c["filename"] == "guide.pdf")
    url = f"/conversations/{chat}/uploads/{guide['document_id']}"
    assert (await client.delete(url)).status_code == 204
    assert (await client.delete(url)).status_code == 404
    files = (await client.get(f"/conversations/{chat}/uploads")).json()
    assert [f["filename"] for f in files] == ["other.pdf"]

    model.replies = [say("", SEARCH | {"id": "s2"}), say("Again [S1] [S2] [S3].")]
    done = (await ask(client, chat, "And now?"))[-1][1]
    assert {c["filename"] for c in done["citations"]} == {"other.pdf"}
    shown = " ".join(message.text for message in model.seen[-1])
    assert "marmalade" not in shown
    assert "with a situation" in shown


async def test_a_file_is_removed_only_by_its_own_browser_and_not_while_answering(
    client, model, mine
):
    chat = (await client.post("/conversations", headers=mine)).json()["id"]
    await add_guide(chat)
    document = (await client.get(f"/conversations/{chat}/uploads")).json()[0]["id"]
    url = f"/conversations/{chat}/uploads/{document}"
    assert (await client.delete(url)).status_code == 403
    release = asyncio.Event()

    async def wait():
        await release.wait()
        return say("Hi.")

    model.replies = [wait]
    turn = await start(client, chat)
    assert (await client.delete(url, headers=mine)).status_code == 409
    release.set()
    await turn.wait()
    assert (await client.delete(url, headers=mine)).status_code == 204
