# Raised by the worker inside whatever code is running. Broad "except" blocks must let it pass.
from celery.exceptions import SoftTimeLimitExceeded as TimeLimitReached

__all__ = ["IngestionError", "TimeLimitReached", "TransientIngestionError"]


class IngestionError(Exception):
    """Processing can't succeed, so it isn't retried. The message is shown to the user."""


class TransientIngestionError(Exception):
    """Processing may succeed later. The message is shown if every attempt fails."""


class DocumentRemoved(Exception):
    """The user removed the file meanwhile, so there is nothing left to do."""
