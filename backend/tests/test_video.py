"""Videos: the header, the checks at upload, and what is made of Gemini's reply.

Nothing is sent to Google here. The fake answers with what the real model gave for a real clip.
"""

import json
import struct
import time
from types import SimpleNamespace

import pytest
from google.genai import types
from google.genai.errors import ClientError, ServerError
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.resources.ingestion import embedder, jobs, video
from app.resources.ingestion.errors import IngestionError, TransientIngestionError
from app.resources.ingestion.models import Chunk
from app.resources.ingestion.mp4 import BrokenVideo, looks_like_video, read_info
from app.resources.ingestion.pipeline import process_document
from app.resources.uploads import validation
from app.resources.uploads.models import Document
from app.resources.uploads.validation import check_file
from app.utils.db.postgres import get_sync_engine
from app.utils.errors import AppError
from app.utils.llm import MissingSettingError
from tests.helpers import FakeEmbeddings, box, make_video
from tests.test_ingestion import add_document, load

AD = make_video(30)
REPLY = {
    "summary": "An ad for Marigold & Thread quilts.",
    "segments": [
        {
            "start": "00:00",
            "end": "00:05",
            "spoken": "Remember the first cold night last year?",
            "on_screen": "The first cold night",
            "visual": "A window with snow falling outside.",
        },
        {
            "start": "00:05",
            "end": "00:26",
            "spoken": "Choose from three weights.",
            "on_screen": "Three weights for three rooms\nTHIN\nMEDIUM\nTHICK",
            "visual": "Three quilts.",
        },
        {
            "start": "00:26",
            "end": "00:30",
            "spoken": "",
            "on_screen": "Find yours",
            "visual": "A button.",
        },
    ],
}


def response(reply=REPLY, finish=types.FinishReason.STOP, **values):
    text = reply if isinstance(reply, str) else json.dumps(reply)
    usage = types.GenerateContentResponseUsageMetadata(
        prompt_token_count=2922, candidates_token_count=511
    )
    part = types.Part(text=text)
    candidate = types.Candidate(
        content=types.Content(role="model", parts=[part]), finish_reason=finish
    )
    fields = {"candidates": [candidate], "usage_metadata": usage} | values
    return types.GenerateContentResponse(**fields)


def segment(start, end, spoken="Words"):
    return {"start": start, "end": end, "spoken": spoken, "on_screen": "", "visual": ""}


class FakeGemini:
    """Files and one model. `replies` are answers or errors, in order; the last one repeats."""

    def __init__(self, *replies, states=("ACTIVE",)) -> None:
        self.replies, self.states = list(replies) or [response()], list(states)
        self.asked, self.uploaded, self.deleted = [], [], []
        self.files = SimpleNamespace(upload=self._upload, get=self._get, delete=self._delete)
        self.models = SimpleNamespace(generate_content=self._generate)

    def _file(self):
        state = self.states.pop(0) if len(self.states) > 1 else self.states[0]
        return types.File(name="files/1", uri="https://files/1", state=state)

    def _upload(self, *, file, config):
        self.uploaded.append((file.read(), config))
        return self._file()

    def _get(self, *, name):
        return self._file()

    def _delete(self, *, name):
        self.deleted.append(name)

    def _generate(self, **request):
        self.asked.append(request)
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return reply


@pytest.fixture
def gemini(monkeypatch):
    monkeypatch.setattr(video.time, "sleep", lambda _: None)

    def use(*replies, **options):
        fake = FakeGemini(*replies, **options)
        monkeypatch.setattr(video, "get_gemini_client", lambda _: fake)
        return fake

    return use


def watch(data=AD, media_type="video/mp4"):
    return video.watch(data, media_type, time.monotonic() + 200)


def error(code, message="", status="X"):
    kind = ServerError if code >= 500 else ClientError
    return kind(code, {"error": {"code": code, "message": message, "status": status}})


# --- the header ---


@pytest.mark.parametrize(
    ("data", "seconds"),
    [
        (make_video(30), 30),
        (make_video(34.5), 34.5),
        (make_video(90, version=1), 90),
        (make_video(30, moov_last=True), 30),  # as cameras write it
        (make_video(30, ftyp=False), 30),  # as old QuickTime wrote it
    ],
)
def test_the_length_is_read_from_the_header(data, seconds):
    assert looks_like_video(data)
    info = read_info(data)
    assert (info.seconds, info.has_picture, info.has_sound) == (seconds, True, True)


def test_a_video_without_sound():
    assert read_info(make_video(30, sound=False)).has_sound is False


@pytest.mark.parametrize(
    "data",
    [
        AD[:60],
        AD[:-20].replace(b"moov", b"free"),
        make_video(0),
        make_video(30, scale=0),
        make_video(30, length=0xFFFFFFFF),
        box(b"ftyp", b"isom") + struct.pack(">I4s", 4, b"moov"),  # a size that can't be
        box(b"ftyp", b"isom") + struct.pack(">I4s", 1, b"moov"),  # its real size is missing
        box(b"ftyp", b"isom") + box(b"moov", box(b"mvhd", b"")),
        b"",
    ],
)
def test_a_broken_header_is_never_an_unexpected_error(data):
    with pytest.raises(BrokenVideo):
        read_info(data)


def test_every_cut_off_file_is_broken_or_readable():
    for length in range(len(AD)):
        try:
            read_info(AD[:length])
        except BrokenVideo:
            pass


# --- checks at upload ---


@pytest.mark.parametrize(
    ("name", "media_type"), [("ad.mp4", "video/mp4"), ("AD.MOV", "video/quicktime")]
)
def test_videos_are_accepted(name, media_type):
    assert check_file(name, AD) == media_type


@pytest.mark.parametrize(
    ("name", "data", "code"),
    [
        ("ad.mp4", b"just text, not a video", "not_a_video"),
        ("ad.mov", b"%PDF-1.7 something", "not_a_video"),
        ("ad.mp4", AD[:60], "broken_video"),
        ("ad.mp4", make_video(30, picture=False), "no_picture"),
        ("ad.mp4", make_video(181), "video_too_long"),
        ("ad.txt", AD, "not_text"),
        ("ad.pdf", AD, "not_a_pdf"),
        ("ad.webm", AD, "unsupported_type"),
    ],
)
def test_bad_videos_get_their_own_message(name, data, code):
    with pytest.raises(AppError) as caught:
        check_file(name, data)
    assert caught.value.code == code


def test_the_length_limit_names_both_lengths(monkeypatch):
    monkeypatch.setattr(validation, "get_settings", lambda: Settings(max_video_seconds=180))
    with pytest.raises(AppError, match="4:12 long. Videos can be up to 3:00"):
        check_file("ad.mp4", make_video(252))
    check_file("ad.mp4", make_video(180.4))


def test_vercel_has_its_own_size_limit():
    megabyte = 1024 * 1024
    assert Settings(vercel=False, max_video_mb=50).max_video_bytes == 50 * megabyte
    assert Settings(vercel=True, max_video_mb=50).max_video_bytes == 4 * megabyte
    assert Settings(vercel=True, max_video_mb=2).max_video_bytes == 2 * megabyte


# --- watching ---


def test_the_timeline_of_a_video(gemini):
    fake = gemini()
    timeline = watch()
    assert [(m.start, m.end) for m in timeline.moments] == [(0, 5), (5, 26), (26, 30)]
    assert timeline.moments[1].on_screen == "Three weights for three rooms THIN MEDIUM THICK"
    assert timeline.warning is None
    assert fake.deleted == ["files/1"]


def test_what_is_sent_to_google(gemini):
    fake = gemini()
    watch(media_type="video/quicktime")
    data, config = fake.uploaded[0]
    assert (data, config.mime_type, config.display_name) == (AD, "video/mov", None)
    picture, prompt = fake.asked[0]["contents"].parts
    assert picture.video_metadata.fps == 1
    assert "30 seconds long" in prompt.text


def test_it_waits_until_the_file_is_ready(gemini):
    fake = gemini(states=["PROCESSING", "PROCESSING", "ACTIVE"])
    assert len(watch().moments) == 3
    assert fake.deleted


def test_a_file_that_never_gets_ready(gemini):
    fake = gemini(states=["PROCESSING"])
    with pytest.raises(TransientIngestionError, match="too busy"):
        video.watch(AD, "video/mp4", time.monotonic() + 1)
    assert fake.deleted


def test_a_file_google_cannot_read(gemini):
    fake = gemini(states=["FAILED"])
    with pytest.raises(IngestionError, match="could not read this video"):
        watch()
    assert fake.deleted and not fake.asked


def test_a_busy_service_is_asked_again(gemini):
    fake = gemini(error(503), error(429), response())
    assert len(watch().moments) == 3
    assert len(fake.asked) == 3


@pytest.mark.parametrize(
    ("failure", "kind", "message"),
    [
        (error(503), TransientIngestionError, "too busy"),
        (error(429, "limit PerDay"), IngestionError, "daily limit"),
        (error(400, "Invalid video"), IngestionError, "could not read this video"),
        (error(400, "API key not valid"), IngestionError, "GEMINI_API_KEY"),
        (error(404, "no such model"), IngestionError, "GEMINI_VIDEO_MODEL"),
    ],
)
def test_provider_failures_have_their_own_message(gemini, failure, kind, message):
    fake = gemini(failure)
    with pytest.raises(kind, match=message):
        watch()
    assert fake.deleted == ["files/1"]


@pytest.mark.parametrize(
    "refusal",
    [
        response(finish=types.FinishReason.SAFETY),
        response(
            candidates=None,
            prompt_feedback=types.GenerateContentResponsePromptFeedback(
                block_reason=types.BlockedReason.PROHIBITED_CONTENT
            ),
        ),
    ],
)
def test_refused_content(gemini, refusal):
    fake = gemini(refusal)
    with pytest.raises(IngestionError, match="refused to describe"):
        watch()
    assert len(fake.asked) == 1


UNUSABLE = [
    response("not json"),
    response(""),
    response({"summary": "Only this"}),
    response(finish=types.FinishReason.MAX_TOKENS),
    response(candidates=[]),
    response({"summary": "", "segments": []}),
    response({"summary": "", "segments": [segment("00:00", "00:05")]}),  # 5 of 30 seconds
    response({"summary": "", "segments": [segment("00:00", "00:30", spoken=" ")]}),
]


@pytest.mark.parametrize("bad", UNUSABLE)
def test_an_unusable_reply_is_asked_for_once_more(gemini, bad):
    fake = gemini(bad, response())
    assert len(watch().moments) == 3
    assert len(fake.asked) == 2


@pytest.mark.parametrize("bad", UNUSABLE)
def test_two_unusable_replies_fail(gemini, bad):
    fake = gemini(bad)
    with pytest.raises(IngestionError, match="could not be described"):
        watch()
    assert len(fake.asked) == 2 and fake.deleted


COARSE = {
    "summary": "",
    "segments": [segment("00:00", "00:18", "One. Two. Three."), segment("00:18", "00:30")],
}


def test_a_coarse_description_is_asked_for_once_more(gemini):
    fake = gemini(response(COARSE), response())
    assert len(watch().moments) == 3
    assert len(fake.asked) == 2


def test_a_coarse_description_is_better_than_none(gemini):
    fake = gemini(response(COARSE))
    assert len(watch().moments) == 2
    assert len(fake.asked) == 2
    gemini(response(COARSE), response("not json"))
    assert len(watch().moments) == 2


def test_a_long_scene_with_one_sentence_is_fine(gemini):
    long = {"summary": "", "segments": [segment("00:00", "00:30", "It took 3.5 hours.")]}
    fake = gemini(response(long))
    assert len(watch().moments) == 1
    assert len(fake.asked) == 1


def test_impossible_times_are_left_out_and_the_rest_is_put_in_order(gemini):
    gemini(
        response(
            {
                "summary": "",
                "segments": [
                    segment("00:20", "00:45", "ends too late"),
                    segment("00:00", "00:20", "first"),
                    segment("00:31", "00:40", "after the end"),
                    segment("00:10", "00:05", "backwards"),
                    segment("soon", "later", "no time"),
                    segment("00:75", "00:80", "no such second"),
                ],
            }
        )
    )
    timeline = watch()
    assert [(m.start, m.end, m.spoken) for m in timeline.moments] == [
        (0, 20, "first"),
        (20, 30, "ends too late"),
    ]
    assert timeline.warning.startswith("4 parts")


def test_no_passage_ends_after_the_video(gemini):
    gemini()
    passages = video.chunks(watch(make_video(29.6)))
    assert [passage.location_end for passage in passages] == [29, 5, 26, 29]


def test_a_damaged_file_costs_no_request(gemini):
    fake = gemini()
    with pytest.raises(IngestionError, match="damaged"):
        watch(AD[:60])
    assert not fake.uploaded


def test_a_missing_key_is_named(monkeypatch):
    def no_key(_):
        raise MissingSettingError("Not set in .env: GEMINI_API_KEY")

    monkeypatch.setattr(video, "get_gemini_client", no_key)
    with pytest.raises(IngestionError, match="GEMINI_API_KEY"):
        watch()


def test_a_file_that_cannot_be_deleted_at_google_does_not_fail_the_job(gemini):
    fake = gemini()
    fake.files.delete = lambda **_: (_ for _ in ()).throw(error(500))
    assert len(watch().moments) == 3


# --- passages ---


def test_passages(gemini):
    gemini()
    summary, opening, *rest = video.chunks(watch())
    assert (summary.section, summary.location_start, summary.location_end) == ("Summary", 0, 30)
    assert summary.text == "An ad for Marigold & Thread quilts."
    assert (opening.section, opening.location_start, opening.location_end) == ("Opening", 0, 5)
    assert opening.text == (
        "Spoken: Remember the first cold night last year?\n"
        "On screen: The first cold night\n"
        "Seen: A window with snow falling outside."
    )
    assert [chunk.section for chunk in rest] == ["Timeline", "Timeline"]
    assert "Spoken" not in rest[1].text


def test_a_silent_video_without_text_says_so(gemini):
    quiet = {
        "start": "00:00",
        "end": "00:30",
        "spoken": "",
        "on_screen": "",
        "visual": "A field.",
    }
    gemini(response({"summary": "A field.", "segments": [quiet]}))
    summary = video.chunks(watch())[0].text
    assert summary == "A field.\nNo speech was heard.\nNo text was seen on screen."


# --- the whole job ---


@pytest.fixture
def embeddings(monkeypatch):
    fake = FakeEmbeddings()
    monkeypatch.setattr(embedder, "get_embeddings", lambda: fake)
    monkeypatch.setattr(embedder.time, "sleep", lambda _: None)
    return fake


def test_a_video_becomes_ready(db, gemini, embeddings, monkeypatch):
    gemini()
    stages, set_stage = [], jobs.set_stage
    monkeypatch.setattr(
        jobs, "set_stage", lambda id_, stage: (stages.append(stage), set_stage(id_, stage))
    )
    document_id = add_document(AD, "video/mp4")
    process_document(document_id)
    document = load(document_id)
    assert (document.status, document.error, document.page_count) == ("ready", None, None)
    assert document.chunk_count == 4
    assert stages == ["watching the video", "embedding 0/4", "saving"]
    with Session(get_sync_engine()) as session:
        places = session.execute(
            select(Chunk.location_start, Chunk.location_end).order_by(Chunk.position)
        ).all()
    assert places == [(0, 30), (0, 5), (5, 26), (26, 30)]


def test_a_video_that_fails_says_why(db, gemini, embeddings):
    gemini(response(finish=types.FinishReason.SAFETY))
    document_id = add_document(AD, "video/mp4")
    process_document(document_id)
    document = load(document_id)
    assert (document.status, document.error) == ("failed", video.REFUSED)
    assert embeddings.calls == 0


def test_a_busy_service_puts_the_video_back_in_the_queue(db, gemini, embeddings):
    gemini(error(503))
    document_id = add_document(AD, "video/mp4")
    with pytest.raises(TransientIngestionError):
        process_document(document_id)
    assert load(document_id).status == "queued"


def test_a_video_removed_while_it_is_watched_is_not_embedded(db, gemini, embeddings):
    fake = gemini()
    document_id = add_document(AD, "video/mp4")
    describe = fake.models.generate_content

    def remove_then_describe(**request):
        with Session(get_sync_engine()) as session, session.begin():
            session.execute(delete(Document).where(Document.id == document_id))
        return describe(**request)

    fake.models.generate_content = remove_then_describe
    process_document(document_id)
    assert embeddings.calls == 0
    assert fake.deleted
