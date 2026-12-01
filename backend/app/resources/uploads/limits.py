"""Refuses a too large upload before its body is read.

FastAPI stores the whole body on disk before the endpoint runs, so a check there is too late
to protect the server.
"""

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import get_settings
from app.utils.errors import AppError, error_response

# Room for the multipart headers around the file.
OVERHEAD_BYTES = 10_000


def too_large() -> AppError:
    limit = get_settings().max_upload_mb
    return AppError(413, "file_too_large", f"This file is larger than {limit} MB.")


class UploadSizeLimit:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and scope["method"] == "POST"
            and scope["path"].endswith("/uploads")
        ):
            error = _check(Headers(scope=scope).get("content-length"))
            if error:
                response = error_response(error.status_code, error.code, error.message)
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


def _check(length: str | None) -> AppError | None:
    if length is None or not length.isdigit():
        return AppError(411, "length_required", "The size of the upload must be known.")
    if int(length) > get_settings().max_upload_bytes + OVERHEAD_BYTES:
        return too_large()
    return None
