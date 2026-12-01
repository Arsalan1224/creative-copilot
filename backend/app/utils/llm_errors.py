"""Sorts provider failures by what can be done about them."""

from enum import Enum


class LLMProblem(Enum):
    BUSY = "busy"  # overloaded, rate limited for a moment, or unreachable: try again
    DAILY_QUOTA = "daily_quota"  # nothing works until the quota resets
    REJECTED = "rejected"  # bad key, unknown model, invalid request: needs a human


def classify(error: BaseException) -> LLMProblem:
    """The libraries wrap the provider's error, so this looks along the chain of causes."""
    for cause in _chain(error):
        code = getattr(cause, "code", None) or getattr(cause, "status_code", None)
        if code == 429:
            return LLMProblem.DAILY_QUOTA if "PerDay" in str(cause) else LLMProblem.BUSY
        if isinstance(code, int) and 400 <= code < 500 and code != 408:
            return LLMProblem.REJECTED
    return LLMProblem.BUSY


def _chain(error: BaseException):
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__
