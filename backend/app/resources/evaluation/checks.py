"""Checks on an answer that code can decide. Each returns what is wrong, or None."""

import re
from collections.abc import Callable, Iterable
from typing import Any

from app.resources.chat.schemas import TurnOut
from app.resources.evaluation.facts import AdFact

# The answer rounds, so a number may be a little off.
TOLERANCE = 0.005
_NUMBER = re.compile(r"\d[\d,]*(?:\.\d+)?")
_TIME = re.compile(r"\b(\d{1,2}):(\d{2})\b")
# The brief asks for timestamps; two seconds off still finds the moment.
TIME_TOLERANCE_S = 2


def run_checks(checks: dict[str, Any], turn: TurnOut, facts: dict[str, Any]) -> dict[str, str]:
    """The checks that failed, and why. Empty means that all hold."""
    if turn.status != "done":
        return {"answered": turn.error or turn.status}
    problems = {
        name: _CHECKS[name](turn, facts.get(value, value) if isinstance(value, str) else value)
        for name, value in checks.items()
    }
    return {name: problem for name, problem in problems.items() if problem}


def _ads(turn: TurnOut, ads: list[AdFact]) -> str | None:
    missing = [ad.ad_id for ad in ads if _position(turn.answer, ad) is None]
    return f"does not name {', '.join(missing)}" if missing else None


def _ads_in_order(turn: TurnOut, ads: list[AdFact]) -> str | None:
    positions = [_position(turn.answer, ad) for ad in ads]
    if None in positions:
        return _ads(turn, ads)
    return None if positions == sorted(positions) else "the ads are in the wrong order"


def _position(answer: str, ad: AdFact) -> int | None:
    found = [answer.find(ad.ad_id), answer.find(ad.ad_name)]
    return min((position for position in found if position >= 0), default=None)


def _numbers(turn: TurnOut, expected: Iterable[float]) -> str | None:
    given = [float(number.replace(",", "")) for number in _NUMBER.findall(turn.answer)]
    missing = [
        f"{value:.2f}"
        for value in expected
        if not any(abs(number - value) <= abs(value) * TOLERANCE for number in given)
    ]
    return f"does not give {', '.join(missing)}" if missing else None


def _cites(turn: TurnOut, wanted: dict[str, Any]) -> str | None:
    cited = [c for c in turn.citations if c["filename"] == wanted["file"]]
    if len(cited) < wanted["at_least"]:
        return f"cites {wanted['file']} {len(cited)} times, expected {wanted['at_least']}"
    if not all(c["location"].startswith(wanted["location"]) for c in cited):
        return f"a citation has no {wanted['location']}"
    return None


def _times(turn: TurnOut, expected: list[int]) -> str | None:
    """The answer gives these seconds of a video, and no time that its sources don't have."""
    given = _seconds(turn.answer)
    missing = [s for s in expected if not any(abs(s - g) <= TIME_TOLERANCE_S for g in given)]
    if missing:
        return f"gives no time near second {', '.join(map(str, missing))}"
    sourced = _seconds(" ".join(citation["location"] for citation in turn.citations))
    made_up = given - sourced
    return f"gives times that no source has: {sorted(made_up)}" if made_up else None


def _seconds(text: str) -> set[int]:
    return {int(minutes) * 60 + int(seconds) for minutes, seconds in _TIME.findall(text)}


def _cites_nothing(turn: TurnOut, _: bool) -> str | None:
    return f"cites {len(turn.citations)} sources" if turn.citations else None


def _quotes(turn: TurnOut, wanted: list[str]) -> str | None:
    """The exact words that were cited, not the whole passage around them."""
    quoted = "\n".join(quote for citation in turn.citations for quote in citation["quotes"])
    missing = [words for words in wanted if not re.search(words, quoted, re.IGNORECASE)]
    return f"cites no rule about: {'; '.join(missing)}" if missing else None


def _mentions(turn: TurnOut, wanted: list[str]) -> str | None:
    missing = [words for words in wanted if words.lower() not in turn.answer.lower()]
    return f"does not mention {', '.join(missing)}" if missing else None


def _says(turn: TurnOut, pattern: str) -> str | None:
    found = re.search(pattern, _plain(turn.answer), re.IGNORECASE | re.DOTALL)
    return None if found else f"nothing matches {pattern}"


def _never_says(turn: TurnOut, pattern: str) -> str | None:
    found = re.search(pattern, _plain(turn.answer), re.IGNORECASE)
    return f"says {found.group()!r}" if found else None


def _plain(answer: str) -> str:
    return answer.replace("’", "'").replace("*", "")


_CHECKS: dict[str, Callable[[TurnOut, Any], str | None]] = {
    "ads": _ads,
    "ads_in_order": _ads_in_order,
    "numbers": _numbers,
    "cites": _cites,
    "cites_nothing": _cites_nothing,
    "quotes": _quotes,
    "mentions": _mentions,
    "times": _times,
    "says": _says,
    "never_says": _never_says,
}
