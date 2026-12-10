import os
import uuid
from sqlalchemy.ext.asyncio import create_async_engine, async_sessionmaker, AsyncSession
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.pool import NullPool
from app.config import settings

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

AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,
)

async def get_async_session():
    async with AsyncSessionLocal() as session:
        yield session
