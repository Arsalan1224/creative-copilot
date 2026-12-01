"""Asks the evaluation questions, grades the answers, and prints a table.

Run: docker compose run --rm api python -m app.resources.evaluation.runner
With Langfuse keys the run also appears there under Experiments, with a trace for every item.
"""

import argparse
import asyncio
import json
import logging
import statistics
import sys
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any
from uuid import UUID

import yaml
from langchain_core.language_models import BaseChatModel
from langfuse import Evaluation
from langfuse.langchain import CallbackHandler
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.resources.ads.models import Ad
from app.resources.chat import services as chat
from app.resources.chat import turns
from app.resources.chat.schemas import TurnOut
from app.resources.engine.agent import forget
from app.resources.engine.prompt import PROMPT_VERSION
from app.resources.evaluation.checks import run_checks
from app.resources.evaluation.facts import fill, load_facts
from app.resources.evaluation.judge import Grade, judge
from app.resources.ingestion.pipeline import process_document
from app.resources.uploads import services as uploads
from app.utils.db.postgres import get_engine
from app.utils.db.psycopg_pool import create_pool
from app.utils.errors import AppError
from app.utils.langfuse_client import get_langfuse
from app.utils.llm import MissingSettingError, get_chat_model, get_embeddings
from app.utils.llm_errors import MESSAGES, LLMProblem

DATASET = Path(__file__).with_name("dataset.yaml")
# In every chat, unless an item names its own.
SAMPLE_FILES = ("brand_guide.pdf", "campaign_brief.txt")
JUDGE_PASS = 0.7
PASS_RATE = 0.9
# The free tier allows few requests a minute, so a busy service is waited for.
WAITS_S = (20, 40, 60)
FILE_LIMIT_S = 120


class NotReady(Exception):
    """Something the evaluation needs is missing. The message says what to do."""


@dataclass
class Result:
    id: str
    type: str
    question: str
    answer: str = ""
    passed: bool = False
    problems: dict[str, str] = field(default_factory=dict)
    judge_score: float | None = None
    judge_reason: str | None = None  # "not graded" if its reply could not be used
    latency_ms: int | None = None
    tokens: int = 0
    cost: float | None = None
    tools: list[str] = field(default_factory=list)
    trace_url: str | None = None


class Evaluator:
    def __init__(self, items: list[dict], facts: dict, files: dict[str, bytes], pause_s: float):
        self.items = {item["id"]: item for item in items}
        self.results: dict[str, Result] = {}
        self.judge_model: BaseChatModel | None = get_chat_model(model=get_settings().judge_model)
        self.conversations: list[UUID] = []
        self.skipped: list[str] = []
        self.stopped: str | None = None  # why the rest can't be asked
        self._facts, self._files, self._pause_s = facts, files, pause_s
        self._turns: dict[str, TurnOut] = {}

    async def ask(self, item: dict) -> TurnOut:
        """Every try is a new chat, so a failed one leaves nothing behind."""
        for wait_s in (*WAITS_S, None):
            if self.stopped:
                raise NotReady(self.stopped)
            turn = await self._ask_once(item)
            if turn.error == MESSAGES[LLMProblem.DAILY_QUOTA]:
                self.stopped = turn.error
                raise NotReady(turn.error)
            if turn.error != MESSAGES[LLMProblem.BUSY] or wait_s is None:
                break
            print(f"{item['id']}: the AI service is busy, waiting {wait_s} s")
            await asyncio.sleep(wait_s)
        self._turns[item["id"]] = turn
        await asyncio.sleep(self._pause_s)
        return turn

    async def grade(self, item: dict) -> Result:
        turn = self._turns[item["id"]]
        problems = run_checks(item["checks"], turn, self._facts)
        grade = None
        if "reference" in item and turn.status == "done":
            grade = await self._judge(item, turn)
        if grade and grade.score < JUDGE_PASS:
            problems["judge"] = f"{grade.score}: {grade.reason}"
        result = Result(
            id=item["id"],
            type=item["type"],
            question=item["ask"][-1],
            answer=turn.answer,
            passed=not problems,
            problems=problems,
            latency_ms=turn.latency_ms,
            tokens=(turn.input_tokens or 0) + (turn.output_tokens or 0),
            cost=turn.cost,
            tools=[step["name"] for step in turn.timeline if step["type"] == "tool"],
        )
        if "reference" in item:
            result.judge_score = grade.score if grade else None
            result.judge_reason = grade.reason if grade else "not graded"
        langfuse = get_langfuse()
        if langfuse and turn.trace_id:
            result.trace_url = langfuse.get_trace_url(trace_id=turn.trace_id)
        self.results[result.id] = result
        print(f"{result.id}: {'pass' if result.passed else f'FAIL {problems}'}", flush=True)
        return result

    async def _ask_once(self, item: dict) -> TurnOut:
        conversation_id = await self.new_chat(item.get("files", SAMPLE_FILES))
        async with create_pool() as pool:
            for message in item["ask"]:
                turn = await (await self._start(pool, conversation_id, message)).wait()
                if turn.status != "done":
                    break
            return turn

    async def new_chat(self, names: Iterable[str]) -> UUID:
        """With these sample files."""
        async with _session() as session:
            conversation = await chat.create(session, None)
        self.conversations.append(conversation.id)
        for name in names:
            async with _session() as session:
                await uploads.upload(session, conversation.id, name, self._files[name])
        return conversation.id

    async def _start(self, pool, conversation_id: UUID, message: str) -> turns.Turn:
        while True:
            try:
                async with _session() as session:
                    return await turns.start(session, pool, conversation_id, message)
            except AppError as error:
                if error.code == "daily_limit":
                    self.stopped = error.message
                    raise NotReady(error.message) from error
                if error.code != "too_many_messages":  # our own limit, shared with the live app
                    raise
                await asyncio.sleep(10)

    async def _judge(self, item: dict, turn: TurnOut) -> Grade | None:
        config = {"callbacks": [CallbackHandler()]} if get_langfuse() else {}
        config["run_name"] = "judge_answer"
        reference = fill(item["reference"], self._facts)
        return await judge(self.judge_model, item["ask"][-1], reference, turn.answer, config)


async def prepare(samples: Path, only: list[str], pause_s: float) -> Evaluator:
    """Checks that everything is there before anything is asked."""
    items = yaml.safe_load(DATASET.read_text(encoding="utf-8"))
    if only:
        items = [item for item in items if item["id"] in only]
    items, skipped = _without_missing_files(items, samples)
    if not items:
        raise NotReady(f"nothing to ask, {', '.join(skipped)} have no file.")
    try:
        get_chat_model(), get_embeddings()
    except MissingSettingError as error:
        raise NotReady(f"{error}. Copy .env.example to .env and fill it in.") from error
    files = {}
    for name in sorted({name for item in items for name in item.get("files", SAMPLE_FILES)}):
        path = samples / name
        if not path.is_file():
            raise NotReady(f"{path} is missing. Run this from the project folder.")
        files[name] = path.read_bytes()
    async with _session() as session:
        if not await session.scalar(select(func.count()).select_from(Ad)):
            raise NotReady(
                "There are no ads. Run: docker compose run --rm api python -m scripts.seed_ads"
            )
        facts = await load_facts(session)
    evaluator = Evaluator(items, facts, files, pause_s)
    evaluator.skipped = skipped
    await _process(await evaluator.new_chat(files))
    await get_engine().dispose()  # the questions run in another event loop
    return evaluator


def _without_missing_files(items: list[dict], samples: Path) -> tuple[list[dict], list[str]]:
    """Leaves out items whose own file is not here. The sample documents must be there."""
    kept, skipped = [], []
    for item in items:
        own = set(item.get("files", ())) - set(SAMPLE_FILES)
        missing = sorted(name for name in own if not (samples / name).is_file())
        if missing:
            skipped.append(item["id"])
            print(f"{item['id']}: skipped, {', '.join(missing)} is not in {samples}")
        else:
            kept.append(item)
    return kept, skipped


async def _process(conversation_id: UUID) -> None:
    """Here and not only in the worker, which may not be running."""
    async with asyncio.timeout(FILE_LIMIT_S):
        while True:
            async with _session() as session:
                documents = await uploads.list_documents(session, conversation_id)
            for document in documents:
                if document.status == "failed":
                    raise NotReady(f"{document.filename} could not be read: {document.error}")
            waiting = [document.id for document in documents if document.status != "ready"]
            if not waiting:
                return
            for document_id in waiting:
                await asyncio.to_thread(process_document, document_id)
            await asyncio.sleep(1)


async def clean_up(evaluator: Evaluator) -> None:
    async with create_pool() as pool:
        for conversation_id in evaluator.conversations:
            async with _session() as session:
                await chat.delete(session, conversation_id)
            await forget(pool, conversation_id)
    await get_engine().dispose()


def run_with_langfuse(evaluator: Evaluator, name: str) -> str | None:
    """As a Langfuse experiment: https://langfuse.com/docs/evaluation/experiments"""

    async def ask(*, item: dict, **_: Any) -> str:
        turn = await evaluator.ask(evaluator.items[item["metadata"]["id"]])
        return turn.answer or turn.error or turn.status

    async def grade(*, metadata: dict, **_: Any) -> list[Evaluation]:
        result = await evaluator.grade(evaluator.items[metadata["id"]])
        comment = "; ".join(f"{k}: {v}" for k, v in result.problems.items()) or None
        scores = [
            Evaluation(name="passed", value=result.passed, data_type="BOOLEAN", comment=comment)
        ]
        if result.judge_score is not None:
            scores.append(
                Evaluation(name="judge", value=result.judge_score, comment=result.judge_reason)
            )
        return scores

    def pass_rate(**_: Any) -> Evaluation:
        return Evaluation(name="pass_rate", value=_pass_rate(evaluator))

    settings = get_settings()
    experiment = get_langfuse().run_experiment(
        name="creative-copilot",
        run_name=name,
        data=[
            {
                "input": item["ask"][-1],
                "expected_output": item.get("reference") or json.dumps(item["checks"]),
                "metadata": {"id": item["id"], "type": item["type"]},
            }
            for item in evaluator.items.values()
        ],
        task=ask,
        evaluators=[grade],
        run_evaluators=[pass_rate],
        max_concurrency=1,  # the free tier is slow anyway
        metadata={"model": str(settings.chat_model), "prompt_version": PROMPT_VERSION},
    )
    return getattr(experiment, "experiment_url", None) or experiment.dataset_run_url


async def run_locally(evaluator: Evaluator) -> None:
    for item in evaluator.items.values():
        await evaluator.ask(item)
        await evaluator.grade(item)
    await get_engine().dispose()


def _session() -> AsyncSession:
    return AsyncSession(get_engine(), expire_on_commit=False)


def _pass_rate(evaluator: Evaluator) -> float:
    passed = sum(result.passed for result in evaluator.results.values())
    return passed / len(evaluator.items)


def report(evaluator: Evaluator, name: str, url: str | None) -> dict[str, Any]:
    settings = get_settings()
    results = list(evaluator.results.values())
    costs = [result.cost for result in results if result.cost is not None]
    times = [result.latency_ms for result in results if result.latency_ms is not None]
    return {
        "run": name,
        "chat_model": settings.chat_model,
        "judge_model": settings.judge_model,
        "thinking_level": settings.thinking_level,
        "prompt_version": PROMPT_VERSION,
        "passed": sum(result.passed for result in results),
        "total": len(evaluator.items),
        "skipped": evaluator.skipped,
        "median_latency_ms": round(statistics.median(times)) if times else None,
        "median_cost_usd": round(statistics.median(costs), 6) if costs else None,
        "total_cost_usd": round(sum(costs), 6) if costs else None,
        "cost_note": "Paid-plan price of the graded turn. The free tier charges nothing.",
        "langfuse_url": url,
        "results": [asdict(result) for result in results],
    }


def print_table(data: dict[str, Any]) -> None:
    print(f"\n{'':4} {'':4} {'type':10} {'judge':>6} {'time':>6} {'tokens':>7} {'cost':>8}  tools")
    for r in data["results"]:
        judged = "" if r["judge_reason"] is None else r["judge_score"]
        judged = "n/g" if judged is None else judged
        cost = "" if r["cost"] is None else f"${r['cost']:.4f}"
        print(
            f"{r['id']:4} {'ok' if r['passed'] else 'FAIL':4} {r['type']:10} {judged:>6} "
            f"{(r['latency_ms'] or 0) / 1000:>5.1f}s {r['tokens']:>7} {cost:>8}  "
            f"{', '.join(r['tools'])}"
        )
        for check, problem in r["problems"].items():
            print(f"          {check}: {problem}")
    print(
        f"\n{data['passed']} of {data['total']} passed. Median {data['median_latency_ms']} ms and "
        f"${data['median_cost_usd']} per question."
    )
    if data["langfuse_url"]:
        print(f"Langfuse: {data['langfuse_url']}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--only", nargs="*", default=[], help="item ids, such as E1 E3")
    parser.add_argument("--pause", type=float, default=4, help="seconds between questions")
    parser.add_argument("--samples", type=Path, default=Path("/sample_data"))
    parser.add_argument("--out", type=Path, default=Path("/reports/evaluation.json"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.WARNING)

    name = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    evaluator = url = None
    try:
        evaluator = asyncio.run(prepare(args.samples, args.only, args.pause))
        if get_langfuse():
            url = run_with_langfuse(evaluator, name)
        else:
            asyncio.run(run_locally(evaluator))
        if evaluator.stopped:  # Langfuse's runner goes on after an error
            raise NotReady(evaluator.stopped)
    except NotReady as problem:
        print(f"The evaluation stopped: {problem}")
        return 2
    finally:
        if evaluator:
            asyncio.run(clean_up(evaluator))
        if langfuse := get_langfuse():
            langfuse.shutdown()

    data = report(evaluator, name, url)
    print_table(data)
    if not args.only:
        write(data, args.out)
    return 0 if _pass_rate(evaluator) >= PASS_RATE else 1


def write(data: dict[str, Any], path: Path) -> None:
    try:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"Report: {path}")
    except OSError as error:
        print(f"The report could not be written: {error}")


if __name__ == "__main__":
    sys.exit(main())
