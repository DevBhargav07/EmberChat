"""Values that belong to the request or socket that is running now.

A ``ContextVar`` is part of one asyncio task. Two requests that run at the same
time each get their own copy, so a request id, a user id or a SQL counter can
never flow from one request into another.

The middleware sets these values for each request. The auth code, the logging
formatters and the SQL timing hooks only read or update them, so they do not
need to know about each other.
"""

from __future__ import annotations

import contextvars
from dataclasses import dataclass

# Filled by the request middleware, the auth code and the WebSocket handler.
request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar("request_id", default=None)
user_id_var: contextvars.ContextVar[int | None] = contextvars.ContextVar("user_id", default=None)


@dataclass
class RequestStats:
    """Per-request SQL counters, updated by the SQL hooks in app.database."""

    sql_queries: int = 0
    sql_ms: float = 0.0

    def record_sql(self, duration_ms: float) -> None:
        self.sql_queries += 1
        self.sql_ms += duration_ms


# None outside an HTTP request (startup, purge task), so those queries are timed
# and logged but are not added to some other request's totals.
request_stats_var: contextvars.ContextVar[RequestStats | None] = contextvars.ContextVar(
    "request_stats", default=None
)
