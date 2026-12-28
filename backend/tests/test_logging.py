"""Checks for the structured logger, request ids and timing hooks."""

import json
import logging

from app.logging_config import JsonFormatter, TextFormatter, request_id_var, user_id_var


def _record(level: int = logging.INFO) -> logging.LogRecord:
    return logging.LogRecord("app.test", level, __file__, 1, "http_request", (), None)


def test_json_formatter_writes_fields_and_context():
    request_token = request_id_var.set("req-123")
    user_token = user_id_var.set(7)
    try:
        record = _record()
        record.duration_ms = 12.5
        record.status = 200
        entry = json.loads(JsonFormatter().format(record))
    finally:
        request_id_var.reset(request_token)
        user_id_var.reset(user_token)

    assert entry["message"] == "http_request"
    assert entry["level"] == "INFO"
    assert entry["logger"] == "app.test"
    assert entry["request_id"] == "req-123"
    assert entry["user_id"] == 7
    assert entry["duration_ms"] == 12.5
    assert entry["status"] == 200
    assert entry["ts"].endswith("+00:00")


def test_json_formatter_includes_error_text():
    try:
        raise ValueError("boom")
    except ValueError:
        import sys

        record = logging.LogRecord(
            "app.test", logging.ERROR, __file__, 1, "failed", (), sys.exc_info()
        )
    entry = json.loads(JsonFormatter().format(record))
    assert "ValueError: boom" in entry["error"]


def test_text_formatter_is_one_readable_line():
    record = _record()
    record.duration_ms = 3.0
    line = TextFormatter().format(record)
    assert "app.test" in line
    assert "http_request" in line
    assert "duration_ms=3.0" in line


def test_request_id_header_is_returned_and_echoed(client):
    generated = client.get("/chat/health")
    assert generated.headers.get("x-request-id")

    echoed = client.get("/chat/health", headers={"X-Request-ID": "trace-abc"})
    assert echoed.headers["x-request-id"] == "trace-abc"
