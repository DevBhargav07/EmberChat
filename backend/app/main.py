"""Application entry point: create the app and wire its parts together.

This file is the composition root. Routers hold the HTTP endpoints, services
hold reusable database logic, auth holds identity and permissions, and the
middleware handles cross-cutting concerns (CORS, headers, logging).
"""

import asyncio
import logging
import os
import time
from contextlib import asynccontextmanager, suppress

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware

from app import cache
from app.auth import auth
from app.auth.permissions import ensure_crud_permissions, ensure_default_groups
from app.chat_manager import purge_expired_messages
from app.config import settings
from app.database import Base, engine
from app.logging_config import RequestLoggingMiddleware, elapsed_ms, setup_logging
from app.middleware import SecurityHeadersMiddleware
from app.routers import chat, messaging, users
from app.schema import missing_schema_parts

setup_logging()

origins = [o.strip().rstrip("/") for o in settings.cors_origins.split(",") if o.strip()]
logger = logging.getLogger(__name__)

# Serverless functions are frozen between requests, so a background loop there
# only burns cold-start time and never actually purges on schedule. Run it only
# in long-lived processes (local dev, uvicorn, containers).
IS_SERVERLESS = bool(os.getenv("VERCEL"))


@asynccontextmanager
async def lifespan(app: FastAPI):
    # Uvicorn installs its own handlers after this module is imported, so
    # apply our format again here.
    setup_logging()
    started = time.perf_counter()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        missing = await conn.run_sync(missing_schema_parts, Base.metadata)
    if missing:
        detail = ", ".join(sorted(missing))
        logger.error("schema_outdated", extra={"missing": detail})
        raise RuntimeError(
            f"Database schema is out of date; missing: {detail}. "
            "Run 'alembic upgrade head' from the backend folder, then start the app again."
        )

    from app.database import AsyncSessionLocal
    async with AsyncSessionLocal() as session:
        await ensure_crud_permissions(session)
        await ensure_default_groups(session)

    cache_on = await cache.ping()
    logger.info(
        "startup_complete",
        extra={
            "redis_cache": "connected" if cache_on else "off (no REDIS_URL, or unreachable)",
            "serverless": IS_SERVERLESS,
            "purge_task": not IS_SERVERLESS,
            "duration_ms": elapsed_ms(started),
        },
    )

    purge_task = None if IS_SERVERLESS else asyncio.create_task(purge_expired_messages())
    try:
        yield
    finally:
        # Cancel AND await, otherwise shutdown leaves a pending task behind
        # (Python logs "Task was destroyed but it is pending!" on every reload).
        if purge_task is not None:
            purge_task.cancel()
            with suppress(asyncio.CancelledError):
                await purge_task

        await cache.close()
        await engine.dispose()

app = FastAPI(title="Project Backend Learning", lifespan=lifespan)
app.add_middleware(GZipMiddleware, minimum_size=1000)

app.add_middleware(
    CORSMiddleware,
    allow_origins=origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    max_age=720
)

# Order: the request logger is added last, so it is the outermost layer.
# It adds X-Request-ID, times the whole request and logs one line after the
# response. See docs/LOGGING.md.
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RequestLoggingMiddleware)

app.include_router(users.router)
app.include_router(auth.router)
app.include_router(chat.router)
app.include_router(messaging.router)