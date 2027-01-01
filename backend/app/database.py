import logging
import os
import ssl
import time
import uuid
from urllib.parse import urlparse
from sqlalchemy import event
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool
from app.config import settings
from app.request_context import request_stats_var

query_logger = logging.getLogger("app.sql")

ssl_context = ssl.create_default_context()
ssl_context.check_hostname = False
ssl_context.verify_mode = ssl.CERT_NONE

class Base(DeclarativeBase):
    pass


# asyncpg caches prepared statements per connection. Statement caching is
# unsafe behind PgBouncer (transaction pooling) and in serverless, so keep it
# off in both cases. These arguments only exist for asyncpg, so pass them for
# Postgres and nothing at all for SQLite (dev).
if settings.database_url.startswith("postgresql+asyncpg"):
    _connect_args = {
        "statement_cache_size": 0,
        "prepared_statement_cache_size": 0,
        "prepared_statement_name_func": lambda: f"__asyncpg_{uuid.uuid4()}__",
        "ssl": (
            False
            if urlparse(settings.database_url).hostname in {"localhost", "127.0.0.1"}
            else ssl_context
        )
    }
else:
    _connect_args = {}

# Serverless (Vercel) starts a short-lived process per request: a pool there
# would either be discarded almost immediately or exhaust the database's
# connection limit, so keep NullPool. Everywhere else (uvicorn, docker, dev)
# reuse connections instead of opening a new TCP+TLS+auth handshake per request.
if os.getenv("VERCEL") or settings.database_pool_size <= 0:
    engine = create_async_engine(
        settings.database_url,
        poolclass=NullPool,
        connect_args=_connect_args,
    )
else:
    engine = create_async_engine(
        settings.database_url,
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_timeout=10,
        pool_recycle=1800,
        pool_pre_ping=True,
        connect_args=_connect_args,
    )

# Timing for every SQL statement. Each statement is added to the SQL counters
# of the current request (see app.request_context), so the http_request log
# line shows how many queries ran and how long they took. Slow queries always
# log a warning; with LOG_SQL=1 every statement logs at INFO. Parameters are
# never logged because they can hold password hashes and email addresses.
def _before_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    context._query_started = time.perf_counter()


def _after_cursor_execute(conn, cursor, statement, parameters, context, executemany):
    started = getattr(context, "_query_started", None)
    if started is None:
        return
    duration_ms = (time.perf_counter() - started) * 1000
    stats = request_stats_var.get()
    if stats is not None:
        stats.record_sql(duration_ms)
    rounded_ms = round(duration_ms, 2)
    if duration_ms >= settings.slow_query_ms:
        query_logger.warning("slow_query", extra={"duration_ms": rounded_ms, "sql": statement})
    elif settings.log_sql:
        query_logger.info("sql_query", extra={"duration_ms": rounded_ms, "sql": statement})


event.listen(engine.sync_engine, "before_cursor_execute", _before_cursor_execute)
event.listen(engine.sync_engine, "after_cursor_execute", _after_cursor_execute)


AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

async def get_async_session():
    async with AsyncSessionLocal() as session:
        yield session
