"""Structured logging, request tracing and timing for the backend.

Every log line is one JSON object, written to stdout and to rotating files
(logs/app.log for everything, logs/error.log for errors only). A log collector (Loki, CloudWatch,
Datadog, ...) can read the fields directly, and lines from many instances can be
joined by ``request_id`` because the id is read from, or written to, the
``X-Request-ID`` header.

Settings come from app.config.settings (environment variables):

    LOG_LEVEL        DEBUG, INFO (default), WARNING, ERROR
    LOG_FORMAT       json (default) or text, for a human at a terminal
    LOG_SQL          "1" logs every SQL statement at INFO (never parameters)
    SLOW_QUERY_MS    queries at or above this time log a warning (default 200)
    SLOW_REQUEST_MS  requests at or above this time log a warning (default 1000)
    SQL_QUERY_WARN_COUNT  requests at or above this query count log a warning (default 10)
    LOG_CONSOLE_LEVEL     smallest level shown in the terminal (default INFO)
    LOG_TO_FILE           "0" turns the log files off (default on; always off on Vercel)
    LOG_DIR               folder for the log files (default backend/logs)
    LOG_FILE_MAX_MB       rotate a file at this size (default 10)
    LOG_BACKUP_COUNT      old files kept per log (default 5)
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler
from typing import Any

from starlette.datastructures import Headers

from app.config import BASE_DIR, settings
from app.request_context import RequestStats, request_id_var, request_stats_var, user_id_var

__all__ = [
    "JsonFormatter",
    "RequestLoggingMiddleware",
    "TextFormatter",
    "elapsed_ms",
    "request_id_var",
    "setup_logging",
    "user_id_var",
]

logger = logging.getLogger("app.http")

# Attributes every LogRecord already has. Everything else came from `extra`
# and is copied into the JSON line as a field.
_STANDARD_ATTRS = frozenset(vars(logging.LogRecord("", 0, "", 0, "", (), None))) | {"message", "asctime"}


def elapsed_ms(started: float) -> float:
    """Milliseconds since a time.perf_counter() value, rounded to 0.01 ms."""
    return round((time.perf_counter() - started) * 1000, 2)


def _extra_fields(record: logging.LogRecord) -> dict[str, Any]:
    return {key: value for key, value in record.__dict__.items() if key not in _STANDARD_ATTRS}


def _context_fields() -> dict[str, Any]:
    """Request and user ids that every log line of the current task carries."""
    fields: dict[str, Any] = {}
    if request_id := request_id_var.get():
        fields["request_id"] = request_id
    if (user_id := user_id_var.get()) is not None:
        fields["user_id"] = user_id
    return fields


class JsonFormatter(logging.Formatter):
    """One JSON object per line, with request and user ids on every line."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key, value in _context_fields().items():
            payload.setdefault(key, value)
        for key, value in _extra_fields(record).items():
            payload.setdefault(key, value)
        if record.exc_info:
            payload["error"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, ensure_ascii=False)


class TextFormatter(logging.Formatter):
    """Readable single-line format for local development (LOG_FORMAT=text)."""

    def format(self, record: logging.LogRecord) -> str:
        parts = [f"{key}={value}" for key, value in _context_fields().items()]
        parts += [f"{key}={value}" for key, value in _extra_fields(record).items()]
        line = f"{record.levelname:<7} {record.name}: {record.getMessage()}"
        if parts:
            line += " | " + " ".join(parts)
        if record.exc_info:
            line += "\n" + self.formatException(record.exc_info)
        return line


def _level(name: str) -> int:
    return getattr(logging, name.upper(), logging.INFO)


def _file_handlers() -> list[logging.Handler]:
    """app.log gets everything at LOG_LEVEL, error.log only errors."""
    log_dir = BASE_DIR / settings.log_dir  # an absolute LOG_DIR replaces BASE_DIR
    log_dir.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = []
    for filename, level in (("app.log", _level(settings.log_level)), ("error.log", logging.ERROR)):
        handler = RotatingFileHandler(
            log_dir / filename,
            maxBytes=settings.log_file_max_mb * 1024 * 1024,
            backupCount=settings.log_backup_count,
            encoding="utf-8",
        )
        handler.setLevel(level)
        handler.setFormatter(JsonFormatter())  # always JSON, so files can be searched
        handlers.append(handler)
    return handlers


def setup_logging() -> None:
    """Install the terminal and file handlers on the root logger.

    Safe to call more than once. Uvicorn sets up its own text handlers after
    the app module is imported, so lifespan calls this again at startup.
    """
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, "_emberchat_handler", False):
            root.removeHandler(handler)
            if isinstance(handler, logging.FileHandler):
                handler.close()

    stream = logging.StreamHandler(sys.stdout)
    stream.setFormatter(JsonFormatter() if settings.log_format.lower() == "json" else TextFormatter())
    stream.setLevel(_level(settings.log_console_level))
    handlers: list[logging.Handler] = [stream]

    file_error = None
    # Vercel's filesystem is read-only, so only stdout works there
    if settings.log_to_file and not os.getenv("VERCEL"):
        try:
            handlers += _file_handlers()
        except OSError as exc:
            file_error = exc  # never stop the app because of logging

    for handler in handlers:
        handler._emberchat_handler = True  # type: ignore[attr-defined]
        root.addHandler(handler)
    root.setLevel(_level(settings.log_level))

    if file_error:
        logging.getLogger(__name__).warning("log_files_disabled", extra={"reason": str(file_error)})

    # Drop uvicorn's own handlers so every line uses the same format. The
    # request middleware logs every HTTP request, so uvicorn's access line
    # would only be a duplicate.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
    logging.getLogger("uvicorn.access").disabled = True


def _client_ip(headers: Headers, scope: dict[str, Any]) -> str | None:
    forwarded = headers.get("x-forwarded-for")
    if forwarded:
        return forwarded.split(",")[0].strip()
    client = scope.get("client")
    return client[0] if client else None


class RequestLoggingMiddleware:
    """Give each HTTP request an id, time it, and write one log line.

    This is a pure ASGI middleware, not BaseHTTPMiddleware: it runs in the same
    task as the route handler, so the user id set by the auth dependency and
    the SQL counters in ``request_stats_var`` are visible in the log line
    written after the response.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        incoming = headers.get("x-request-id")
        request_id = incoming[:64] if incoming else uuid.uuid4().hex
        request_token = request_id_var.set(request_id)
        user_token = user_id_var.set(None)
        stats = RequestStats()
        stats_token = request_stats_var.set(stats)

        method = scope.get("method", "")
        path = scope.get("path", "")  # no query string: it can hold secrets
        client_ip = _client_ip(headers, scope)
        started = time.perf_counter()
        status_code = 500

        async def send_with_request_id(message):
            nonlocal status_code
            if message["type"] == "http.response.start":
                status_code = message["status"]
                response_headers = list(message.get("headers") or [])
                response_headers.append((b"x-request-id", request_id.encode("latin-1")))
                message = {**message, "headers": response_headers}
            await send(message)

        fields = {
            "method": method,
            "path": path,
            "client_ip": client_ip,
        }

        def timing_fields() -> dict[str, Any]:
            return {
                "duration_ms": elapsed_ms(started),
                "sql_queries": stats.sql_queries,
                "sql_ms": round(stats.sql_ms, 2),
            }

        try:
            await self.app(scope, receive, send_with_request_id)
        except Exception:
            logger.exception(
                "http_request_failed",
                extra={**fields, "status": status_code, **timing_fields()},
            )
            raise
        else:
            timing = timing_fields()
            level = (
                logging.WARNING
                if status_code >= 500
                or timing["duration_ms"] >= settings.slow_request_ms
                or timing["sql_queries"] >= settings.sql_query_warn_count
                else logging.INFO
            )
            logger.log(
                level,
                "http_request",
                extra={**fields, "status": status_code, **timing},
            )
        finally:
            request_stats_var.reset(stats_token)
            request_id_var.reset(request_token)
            user_id_var.reset(user_token)