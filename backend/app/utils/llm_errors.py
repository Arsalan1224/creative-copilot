"""Sorts provider failures by what can be done about them."""

from enum import Enum

import httpx
from google.genai.errors import APIError as GeminiError
from openai import OpenAIError


class LLMProblem(Enum):
    BUSY = "busy"  # overloaded, rate limited for a moment, or unreachable: try again
    DAILY_QUOTA = "daily_quota"  # nothing works until the quota resets
    REJECTED = "rejected"  # bad key, unknown model, invalid request: needs a human


MESSAGES = {
    LLMProblem.BUSY: "The AI service is busy. Please try again in a moment.",
    LLMProblem.DAILY_QUOTA: "The free daily limit of the AI service is used up. "
    "Try again tomorrow.",
    LLMProblem.REJECTED: "The AI service refused the request. Check the API key and "
    "model settings.",
}


def classify(error: BaseException) -> LLMProblem:
    """The libraries wrap the provider's error, so this looks along the chain of causes."""
    for cause in _chain(error):
        code = getattr(cause, "code", None) or getattr(cause, "status_code", None)
        if code == 429:
            return LLMProblem.DAILY_QUOTA if "PerDay" in str(cause) else LLMProblem.BUSY
        if isinstance(code, int) and 400 <= code < 500 and code != 408:
            return LLMProblem.REJECTED
    return LLMProblem.BUSY


def is_provider_error(error: BaseException) -> bool:
    kinds = (GeminiError, OpenAIError, httpx.HTTPError)
    return any(isinstance(cause, kinds) for cause in _chain(error))


def _chain(error: BaseException):
    seen: set[int] = set()
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield current
        current = current.__cause__ or current.__context__
