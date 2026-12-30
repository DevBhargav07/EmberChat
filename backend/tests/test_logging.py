"""Checks for the structured logger, request ids and timing hooks."""

import json
import logging

from app.config import settings
from app.logging_config import JsonFormatter, TextFormatter, request_id_var, user_id_var
from test_app import auth_headers, new_user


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


def test_http_request_line_has_sql_query_count_and_time(client, caplog):
    """The response log line shows the number of SQL queries and their total time."""
    caplog.set_level(logging.INFO, logger="app.http")
    _, session = new_user(client)  # registered and logged in before capture

    caplog.clear()
    response = client.get("/users/me", headers=auth_headers(session["access_token"]))
    assert response.status_code == 200

    entries = [
        record
        for record in caplog.records
        if record.name == "app.http" and record.getMessage() == "http_request"
    ]
    assert entries, "the request did not write an http_request line"
    entry = entries[-1]

    # Path: auth user lookup + profile query + selectinloads for groups/permissions.
    assert entry.sql_queries >= 2
    assert entry.sql_ms >= 0
    assert entry.duration_ms >= entry.sql_ms
    assert entry.path == "/users/me"
    assert entry.status == 200


def test_request_without_sql_reports_zero_queries(client, caplog):
    caplog.set_level(logging.INFO, logger="app.http")
    caplog.clear()
    response = client.get("/chat/health")
    assert response.status_code == 200

    entries = [
        record
        for record in caplog.records
        if record.name == "app.http" and record.getMessage() == "http_request"
    ]
    assert entries
    assert entries[-1].sql_queries == 0
    assert entries[-1].sql_ms == 0


def test_many_sql_queries_log_http_request_at_warning(client, caplog, monkeypatch):
    """A request at or above SQL_QUERY_WARN_COUNT logs http_request at WARNING."""
    caplog.set_level(logging.INFO, logger="app.http")
    _, session = new_user(client)  # registered and logged in before capture
    monkeypatch.setattr(settings, "sql_query_warn_count", 2)

    caplog.clear()
    response = client.get("/users/me", headers=auth_headers(session["access_token"]))
    assert response.status_code == 200

    entries = [
        record
        for record in caplog.records
        if record.name == "app.http" and record.getMessage() == "http_request"
    ]
    assert entries
    entry = entries[-1]
    assert entry.levelno == logging.WARNING
    assert entry.sql_queries >= 2
    assert entry.duration_ms < settings.slow_request_ms


def test_few_sql_queries_log_http_request_at_info(client, caplog, monkeypatch):
    """A request below SQL_QUERY_WARN_COUNT stays at INFO."""
    caplog.set_level(logging.INFO, logger="app.http")
    _, session = new_user(client)
    monkeypatch.setattr(settings, "sql_query_warn_count", 100)

    caplog.clear()
    response = client.get("/users/me", headers=auth_headers(session["access_token"]))
    assert response.status_code == 200

    entries = [
        record
        for record in caplog.records
        if record.name == "app.http" and record.getMessage() == "http_request"
    ]
    assert entries
    assert entries[-1].levelno == logging.INFO
    assert entries[-1].sql_queries < 100
