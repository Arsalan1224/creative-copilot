"""The grading itself: a grader that can't fail proves nothing."""

import re
from datetime import UTC, datetime
from uuid import uuid4

import pytest
import yaml
from langchain_core.runnables import RunnableLambda

from app.resources.ads import services as ads
from app.resources.ads.schemas import RankQuery
from app.resources.chat.schemas import TurnOut
from app.resources.evaluation import runner
from app.resources.evaluation.checks import _CHECKS, run_checks
from app.resources.evaluation.facts import AdFact, fill, load_facts
from app.resources.evaluation.judge import Grade, judge
from app.resources.evaluation.runner import DATASET, NotReady
from app.utils.llm import MissingSettingError
from scripts.seed_ads import seed

ITEMS = yaml.safe_load(DATASET.read_text(encoding="utf-8"))
FACTS = {
    "two": [AdFact("AD-0001", "Tea, first", 4.5), AdFact("AD-0002", "Tea, second", 3.25)],
    "values": [1249500.0, 3.33],
}


def turn(answer: str, citations=(), status="done", error=None) -> TurnOut:
    return TurnOut(
        id=uuid4(),
        question="?",
        status=status,
        answer=answer,
        timeline=[],
        citations=list(citations),
        error=error,
        trace_id=None,
        input_tokens=1,
        output_tokens=1,
        cost=None,
        thinking_ms=None,
        latency_ms=1,
        created_at=datetime.now(UTC),
    )


def cite(file="guide.pdf", location="page 2", quote="Use sentence case") -> dict:
    return {"filename": file, "location": location, "quotes": [quote]}


GUIDE = {"file": "guide.pdf", "at_least": 1, "location": "page"}


@pytest.mark.parametrize(
    ("checks", "good", "bad"),
    [
        ({"ads": "two"}, "AD-0001 and Tea, second.", "AD-0001 only."),
        ({"ads_in_order": "two"}, "1. AD-0001 2. AD-0002", "1. AD-0002 2. AD-0001"),
        ({"ads_in_order": "two"}, "AD-0001, AD-0002", "AD-0001"),
        ({"numbers": "values"}, "PKR 1,249,500 and 3.33", "PKR 1,249,500 and 3.50"),
        ({"numbers": "values"}, "1.2 is not it: 1249500.00, 3.33", "about 1.2 million, 3.33"),
        ({"mentions": ["Shop now"]}, 'Use "shop now".', 'Use "Buy now".'),
        ({"says": "not.{0,20}cover"}, "It does **not** cover it.", "It says 25 percent."),
        ({"never_says": r"\d+ ?%"}, "Nothing.", "At most 25%."),
    ],
)
def test_text_checks(checks, good, bad):
    assert run_checks(checks, turn(good), FACTS) == {}
    assert list(run_checks(checks, turn(bad), FACTS)) == list(checks)


@pytest.mark.parametrize(
    ("checks", "good", "bad"),
    [
        ({"cites": GUIDE}, [cite()], []),
        ({"cites": GUIDE}, [cite()], [cite(file="other.pdf")]),
        ({"cites": GUIDE}, [cite()], [cite(location="line 2")]),
        ({"cites": GUIDE | {"at_least": 2}}, [cite(), cite()], [cite()]),
        ({"cites_nothing": True}, [], [cite()]),
        (
            {"quotes": ["sentence case", "medical|doctor"]},
            [cite(), cite(quote="No Medical")],
            [cite()],
        ),
    ],
)
def test_citation_checks(checks, good, bad):
    assert run_checks(checks, turn("x", good), FACTS) == {}
    assert list(run_checks(checks, turn("x", bad), FACTS)) == list(checks)


@pytest.mark.parametrize(
    ("answer", "problem"),
    [
        ("00:00–00:05 snow, 00:05–00:10 bed", None),
        ("0:00 snow, then at 0:05 a bed", None),
        ("00:00–00:05 snow", None),  # 5 is named as an end
        ("00:00 snow", "near second 5"),
        ("Snow and a bed.", "near second 0, 5"),
        ("00:00 snow, 00:05 bed, 00:07 a price", r"no source has: \[7\]"),
    ],
)
def test_times_must_be_there_and_come_from_a_source(answer, problem):
    sources = [cite(location="00:00–00:05"), cite(location="00:05–00:10")]
    problems = run_checks({"times": [0, 5]}, turn(answer, sources), FACTS)
    assert bool(problems) == bool(problem)
    if problem:
        assert re.search(problem, problems["times"])


def test_a_turn_that_failed_never_passes():
    problems = run_checks({}, turn("", status="error", error="Busy"), FACTS)
    assert problems == {"answered": "Busy"}


# --- The dataset ------------------------------------------------------------------------------


def test_the_dataset_is_complete():
    assert [item["id"] for item in ITEMS] == [f"E{n}" for n in range(1, 13)]
    for item in ITEMS:
        assert item["ask"]
        assert set(item["checks"]) <= set(_CHECKS)


async def test_facts_match_the_app_and_every_reference_can_be_filled(session, monkeypatch):
    await seed(session)
    facts = await load_facts(session)
    roas = await ads.rank_ads(session, RankQuery(metric="roas", period="last_month"))
    ctr = await ads.rank_ads(session, RankQuery(metric="ctr"))
    assert [ad.ad_id for ad in facts["top_roas_last_month"]] == [ad.ad_id for ad in roas.ads]
    assert [ad.ad_id for ad in facts["top_ctr"]] == [ad.ad_id for ad in ctr.ads]
    for item in ITEMS:
        assert "{" not in fill(item.get("reference", ""), facts)
        for value in item["checks"].values():
            if isinstance(value, str) and value.isidentifier():
                assert value in facts


# --- The judge --------------------------------------------------------------------------------


class FakeJudge:
    def __init__(self, *replies) -> None:
        self.replies = list(replies)

    def with_structured_output(self, _):
        return RunnableLambda(self._reply)

    def _reply(self, _):
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


GOOD = Grade(score=1, reason="Right.")


@pytest.mark.parametrize(
    ("replies", "grade"),
    [([GOOD], GOOD), ([None, GOOD], GOOD), ([ValueError(), GOOD], GOOD), ([None, None], None)],
)
async def test_the_judge_is_asked_again_once(replies, grade):
    assert await judge(FakeJudge(*replies), "q", "r", "a", {}) == grade


async def test_not_graded_does_not_stop_the_run(monkeypatch):
    item = {"id": "X", "type": "t", "ask": ["?"], "checks": {}, "reference": "r"}
    monkeypatch.setattr(runner, "get_chat_model", lambda **_: FakeJudge(None, None))
    monkeypatch.setattr(runner, "get_langfuse", lambda: None)
    evaluator = runner.Evaluator([item], {}, {}, 0)
    evaluator._turns["X"] = turn("An answer.")
    result = await evaluator.grade(item)
    assert (result.passed, result.judge_score, result.judge_reason) == (True, None, "not graded")


async def test_a_low_grade_fails_the_item(monkeypatch):
    item = {"id": "X", "type": "t", "ask": ["?"], "checks": {}, "reference": "r"}
    low = Grade(score=0.3, reason="Wrong ad.")
    monkeypatch.setattr(runner, "get_chat_model", lambda **_: FakeJudge(low))
    monkeypatch.setattr(runner, "get_langfuse", lambda: None)
    evaluator = runner.Evaluator([item], {}, {}, 0)
    evaluator._turns["X"] = turn("An answer.")
    result = await evaluator.grade(item)
    assert (result.passed, result.problems) == (False, {"judge": "0.3: Wrong ad."})


async def test_a_busy_service_is_waited_for(monkeypatch):
    waits = []

    async def sleep(seconds):
        waits.append(seconds)

    async def ask_once(_):
        return replies.pop(0)

    busy = turn("", status="error", error=runner.MESSAGES[runner.LLMProblem.BUSY])
    replies = [busy, busy, turn("Done.")]
    monkeypatch.setattr(runner, "get_chat_model", lambda **_: None)
    monkeypatch.setattr(runner.asyncio, "sleep", sleep)
    evaluator = runner.Evaluator([], {}, {}, 4)
    monkeypatch.setattr(evaluator, "_ask_once", ask_once)
    assert (await evaluator.ask({"id": "X"})).answer == "Done."
    assert waits == [20, 40, 4]


async def test_a_used_up_daily_quota_stops_the_run(monkeypatch):
    asked = []

    async def ask_once(item):
        asked.append(item["id"])
        return turn("", status="error", error=runner.MESSAGES[runner.LLMProblem.DAILY_QUOTA])

    monkeypatch.setattr(runner, "get_chat_model", lambda **_: None)
    evaluator = runner.Evaluator([], {}, {}, 0)
    monkeypatch.setattr(evaluator, "_ask_once", ask_once)
    for item in ({"id": "A"}, {"id": "B"}):
        with pytest.raises(NotReady, match="daily limit"):
            await evaluator.ask(item)
    assert asked == ["A"]


# --- Before it starts -------------------------------------------------------------------------


async def test_a_missing_key_is_named(monkeypatch, tmp_path):
    def no_key(**_):
        raise MissingSettingError("Not set in .env: GEMINI_API_KEY")

    monkeypatch.setattr(runner, "get_chat_model", no_key)
    with pytest.raises(NotReady, match="GEMINI_API_KEY"):
        await runner.prepare(tmp_path, [], 0)


async def test_missing_files_are_named(monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "get_chat_model", lambda **_: None)
    monkeypatch.setattr(runner, "get_embeddings", lambda: None)
    with pytest.raises(NotReady, match="brand_guide.pdf is missing"):
        await runner.prepare(tmp_path, [], 0)


def test_an_item_without_its_own_file_is_skipped(tmp_path, capsys):
    kept, skipped = runner._without_missing_files(ITEMS, tmp_path)
    assert skipped == ["E11", "E12"]
    assert len(kept) == 10
    assert "E11: skipped, sample_ad.mp4 is not in" in capsys.readouterr().out
    (tmp_path / "sample_ad.mp4").write_text("x")
    assert runner._without_missing_files(ITEMS, tmp_path) == (ITEMS, [])


async def test_only_skipped_items_are_not_a_success(monkeypatch, tmp_path):
    with pytest.raises(NotReady, match="E11, E12 have no file"):
        await runner.prepare(tmp_path, ["E11", "E12"], 0)


async def test_missing_ads_are_named(db, monkeypatch, tmp_path):
    monkeypatch.setattr(runner, "get_chat_model", lambda **_: None)
    monkeypatch.setattr(runner, "get_embeddings", lambda: None)
    for name in runner.SAMPLE_FILES:
        (tmp_path / name).write_text("x")
    with pytest.raises(NotReady, match="There are no ads"):
        await runner.prepare(tmp_path, [], 0)
    await runner.get_engine().dispose()
