"""One error format for the whole API: {"error": {"code", "message", "id"}}.

The client gets a message it can show. The cause goes to the log, next to the same id.
"""

import logging
from uuid import uuid4

import psycopg
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy import exc as sqlalchemy_errors
from sqlalchemy.exc import InterfaceError, OperationalError
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger(__name__)
DATABASE_DOWN = "The database can't be reached right now. Please try again in a moment."
DATABASE_ERRORS = (
    OperationalError,
    InterfaceError,
    sqlalchemy_errors.TimeoutError,
    psycopg.OperationalError,
    psycopg.InterfaceError,
)


class AppError(Exception):
    """An expected failure with a message for the user."""

    def __init__(self, status_code: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message


def is_database_error(error: BaseException) -> bool:
    return isinstance(error, DATABASE_ERRORS)


def error_response(status_code: int, code: str, message: str) -> JSONResponse:
    error_id = uuid4().hex[:8]
    if status_code >= 500:
        logger.error("Error %s: %s %s", error_id, status_code, code)
    body = {"error": {"code": code, "message": message, "id": error_id}}
    return JSONResponse(body, status_code=status_code)


def register_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(AppError, _app_error)
    app.add_exception_handler(HTTPException, _http_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    for error in DATABASE_ERRORS:
        app.add_exception_handler(error, _database_error)


async def _app_error(_: Request, error: AppError) -> JSONResponse:
    return error_response(error.status_code, error.code, error.message)


async def _http_error(_: Request, error: HTTPException) -> JSONResponse:
    return error_response(error.status_code, "http_error", str(error.detail))


async def _validation_error(_: Request, error: RequestValidationError) -> JSONResponse:
    first = error.errors()[0]
    field = ".".join(str(part) for part in first["loc"][1:])
    message = f"{field}: {first['msg']}" if field else first["msg"]
    return error_response(422, "invalid_request", message)


async def _database_error(_: Request, error: Exception) -> JSONResponse:
    logger.error("Database error", exc_info=error)
    return error_response(503, "database_unavailable", DATABASE_DOWN)


class UnexpectedErrors:
    """Turns a bug into a clean 500.

    FastAPI's own handler for this runs outside the CORS middleware, so a browser would
    see only a network failure.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def tracked_send(message: Message) -> None:
            nonlocal started
            started = started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, receive, tracked_send)
        except Exception:
            if started:
                raise
            logger.exception("Unexpected error in %s %s", scope["method"], scope["path"])
            response = error_response(500, "internal_error", "Something went wrong on our side.")
            await response(scope, receive, send)
