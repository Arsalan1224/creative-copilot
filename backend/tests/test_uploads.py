import asyncio
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import update
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.main import create_app
from app.resources.uploads import limits, services
from app.resources.uploads import views as upload_views
from app.resources.uploads.models import Document
from app.resources.uploads.validation import check_file, safe_filename
from app.utils.db.postgres import get_engine
from app.utils.errors import AppError
from tests.helpers import make_pdf

ORIGIN = "http://localhost:3000"


@pytest.fixture
def queued(monkeypatch):
    ids = []
    monkeypatch.setattr(services, "enqueue_document", ids.append)
    monkeypatch.setattr(services, "_last_recovery", float("-inf"))
    return ids


@pytest_asyncio.fixture
async def client(db, queued):
    transport = httpx.ASGITransport(app=create_app())
    headers = {"Origin": ORIGIN, "X-Visitor-Id": str(uuid4())}
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", headers=headers
    ) as client:
        chat = (await client.post("/conversations")).json()["id"]
        client.base_url = f"http://test/conversations/{chat}"
        yield client
    await get_engine().dispose()


def send(client, name="guide.pdf", data=None):
    return client.post("/uploads", files={"file": (name, make_pdf("Hi") if data is None else data)})


async def set_status(status: str, **values) -> None:
    async with AsyncSession(get_engine()) as session, session.begin():
        await session.execute(update(Document).values(status=status, **values))


async def test_an_upload_is_stored_and_queued(client, queued):
    response = await send(client)
    assert response.status_code == 202
    body = response.json()
    assert (body["status"], body["filename"]) == ("queued", "guide.pdf")
    assert [str(i) for i in queued] == [body["id"]]
    assert (await client.get(f"/uploads/{body['id']}")).json() == body
    assert (await client.get("/uploads")).json() == [body]


@pytest.mark.parametrize("status", ["queued", "processing", "ready"])
async def test_the_same_file_twice_returns_the_existing_document(client, queued, status):
    first = await send(client, "a.txt", b"hello")
    await set_status(status)
    second = await send(client, "b.txt", b"hello")
    assert (first.status_code, second.status_code) == (202, 200)
    assert first.json()["id"] == second.json()["id"]
    assert len(queued) == 1


async def test_identical_files_at_the_same_moment_are_stored_once(client, queued):
    responses = await asyncio.gather(*(send(client, "a.txt", b"hello") for _ in range(5)))
    assert sorted(r.status_code for r in responses) == [200, 200, 200, 200, 202]
    assert len({r.json()["id"] for r in responses}) == 1
    assert len(queued) == 1


async def test_a_failed_file_is_processed_again(client, queued):
    first = (await send(client, "a.txt", b"hello")).json()
    await set_status("failed", error="it broke", attempts=3)
    second = await send(client, "a.txt", b"hello")
    assert second.status_code == 202
    assert second.json() | {"created_at": None} == first | {"created_at": None}
    assert len(queued) == 2


async def test_a_queue_that_is_down_fails_the_upload_and_can_be_retried(
    client, monkeypatch, queued
):
    def down(_):
        raise ConnectionError("redis://secret-host")

    monkeypatch.setattr(services, "enqueue_document", down)
    response = await send(client, "a.txt", b"hello")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "queue_unavailable"
    assert "secret-host" not in response.text
    document = (await client.get("/uploads")).json()[0]
    assert document["status"] == "failed"
    assert document["error"] == services.QUEUE_DOWN

    monkeypatch.setattr(services, "enqueue_document", queued.append)
    assert (await send(client, "a.txt", b"hello")).status_code == 202
    assert len(queued) == 1


@pytest.mark.parametrize(
    ("name", "data", "status", "code"),
    [
        ("empty.pdf", b"", 422, "empty_file"),
        ("fake.pdf", b"just text", 422, "not_a_pdf"),
        ("fake.txt", b"\x89PNG\r\n\x1a\n" + bytes(range(256)), 422, "not_text"),
        ("pdf.txt", b"%PDF-1.7 ...", 422, "not_text"),
        ("photo.png", b"\x89PNG", 415, "unsupported_type"),
        ("noextension", b"hello", 415, "unsupported_type"),
    ],
)
async def test_bad_files_get_their_own_message(client, queued, name, data, status, code):
    response = await send(client, name, data)
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)
    assert queued == []


async def test_a_file_over_the_limit_is_refused(client, monkeypatch):
    small = Settings(max_upload_mb=1)
    monkeypatch.setattr(limits, "get_settings", lambda: small)
    monkeypatch.setattr(upload_views, "get_settings", lambda: small)
    for size in (2 * 1024 * 1024, 1024 * 1024 + 1):  # before and after the body is read
        response = await send(client, "a.txt", b"a" * size)
        assert response.status_code == 413
        assert response.json()["error"]["message"] == "This file is larger than 1 MB."


async def test_a_chat_shows_only_its_own_files_under_its_own_names(client, queued):
    first = (await send(client, "a.txt", b"hello")).json()
    own_url = client.base_url
    other = (await client.post("http://test/conversations")).json()["id"]
    client.base_url = f"http://test/conversations/{other}"
    assert (await client.get("/uploads")).json() == []
    for path in (first["id"], f"{first['id']}/file"):
        assert (await client.get(f"/uploads/{path}")).status_code == 404
    assert (await send(client, "secret name.txt", b"hello")).json()["id"] == first["id"]
    client.base_url = own_url
    assert [d["filename"] for d in (await client.get("/uploads")).json()] == ["a.txt"]
    assert len(queued) == 1  # only linked, not processed again


@pytest.mark.parametrize(
    ("limits_", "status", "code"),
    [
        ({"uploads_per_hour": 1}, 429, "too_many_uploads"),
        ({"max_files_per_chat": 1}, 409, "too_many_files"),
        ({"max_stored_mb": 0}, 507, "storage_full"),
    ],
)
async def test_upload_limits(client, queued, monkeypatch, limits_, status, code):
    if code != "storage_full":
        assert (await send(client, "a.txt", b"first")).status_code == 202
    monkeypatch.setattr(services, "get_settings", lambda: Settings(**limits_))
    count = len(queued)
    response = await send(client, "b.txt", b"second")
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)
    assert len((await client.get("/uploads")).json()) == count  # nothing was kept
    assert len(queued) == count


async def test_a_known_file_does_not_count_as_an_upload(client, queued, monkeypatch):
    monkeypatch.setattr(services, "get_settings", lambda: Settings(uploads_per_hour=1))
    for _ in range(3):
        assert (await send(client, "a.txt", b"hello")).is_success
    document = (await client.get("/uploads")).json()[0]["id"]
    assert (await client.delete(f"/uploads/{document}")).status_code == 204
    # removing it does not give the upload back
    assert (await send(client, "a.txt", b"hello")).status_code == 429


async def test_another_file_with_the_same_name_gets_a_number(client):
    async def names():
        return sorted(d["filename"] for d in (await client.get("/uploads")).json())

    assert (await send(client, "guide.txt", b"first")).json()["filename"] == "guide.txt"
    assert (await send(client, "GUIDE.txt", b"second")).json()["filename"] == "GUIDE (2).txt"
    assert (await send(client, "guide (2).txt", b"third")).json()["filename"] == "guide (3).txt"
    # The same content again keeps its place.
    assert (await send(client, "guide.txt", b"first")).json()["filename"] == "guide.txt"
    assert (await send(client, "guide.txt", b"second")).json()["filename"] == "guide (2).txt"
    assert await names() == ["guide (2).txt", "guide (3).txt", "guide.txt"]
    both = await asyncio.gather(*(send(client, "new.txt", text) for text in (b"a", b"b")))
    assert sorted(r.json()["filename"] for r in both) == ["new (2).txt", "new.txt"]


async def test_an_upload_to_an_unknown_chat(client):
    client.base_url = f"http://test/conversations/{uuid4()}"
    assert (await send(client, "a.txt", b"hello")).status_code == 404


@pytest.mark.parametrize(
    ("name", "data", "content_type"),
    [
        ("page.md", b"<script>alert(1)</script>", "text/plain; charset=utf-8"),
        ("guide.pdf", make_pdf("Hi"), "application/pdf"),
    ],
)
async def test_the_original_cant_run_as_a_page(client, name, data, content_type):
    document = (await send(client, name, data)).json()
    response = await client.get(f"/uploads/{document['id']}/file")
    assert (response.content, response.headers["content-type"]) == (data, content_type)
    assert response.headers["x-content-type-options"] == "nosniff"
    assert name in response.headers["content-disposition"]


async def test_an_upload_of_unknown_size_is_refused(client):
    async def body():
        yield b"data"

    assert (await client.post("/uploads", content=body())).status_code == 411


async def test_unknown_documents(client):
    assert (await client.get(f"/uploads/{uuid4()}")).status_code == 404
    response = await client.get("/uploads/not-an-id")
    assert response.status_code == 422
    assert set(response.json()["error"]) == {"code", "message", "id"}


async def test_reading_the_status_recovers_stuck_documents(client, monkeypatch):
    calls = []
    monkeypatch.setattr(services.jobs, "recover_unfinished", lambda enqueue: calls.append(enqueue))
    await client.get("/uploads")
    await client.get("/uploads")
    assert len(calls) == 1  # at most once in a while


async def test_the_status_can_be_read_when_recovery_fails(client, monkeypatch):
    def broken(_):
        raise RuntimeError

    monkeypatch.setattr(services.jobs, "recover_unfinished", broken)
    assert (await client.get("/uploads")).status_code == 200


@pytest.mark.parametrize(
    ("error", "status", "code"),
    [
        (RuntimeError("secret"), 500, "internal_error"),
        (OperationalError("SELECT", {}, Exception("secret")), 503, "database_unavailable"),
        (AppError(409, "conflict", "Shown"), 409, "conflict"),
    ],
)
async def test_errors_are_clean_and_readable_by_the_browser(
    client, monkeypatch, error, status, code
):
    async def broken(*_):
        raise error

    monkeypatch.setattr(services, "list_documents", broken)
    response = await client.get("/uploads")
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)
    assert "secret" not in response.text
    assert response.headers["access-control-allow-origin"] == ORIGIN


@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("../../etc/passwd.txt", "passwd.txt"),
        ("C:\\Users\\me\\guide.PDF", "guide.pdf"),
        ("a\x00b\u202e.txt", "ab.txt"),
        ("  my   guide .pdf", "my guide.pdf"),
        (".pdf", "document.pdf"),
        ("", "document"),
        ("گائیڈ.pdf", "گائیڈ.pdf"),
        ("x" * 300 + ".pdf", "x" * 116 + ".pdf"),
    ],
)
def test_file_names_are_made_safe(name, expected):
    assert safe_filename(name) == expected


def test_a_text_file_with_a_few_odd_characters_is_accepted():
    assert check_file("a.txt", b"A normal sentence. " * 20 + b"\x00") == "text/plain"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-16", "cp1252"])
def test_text_encodings_are_accepted(encoding):
    assert check_file("a.md", "Café – 5 €".encode(encoding)) == "text/markdown"
