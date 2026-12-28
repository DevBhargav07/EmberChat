import os
import time
import logging
import asyncio
from contextlib import asynccontextmanager, suppress
from fastapi import FastAPI
from starlette.datastructures import Headers, MutableHeaders
from app.routers import users, chat, messaging
from app.chat_manager import purge_expired_messages
from app.auth import auth
from app.auth.permissions import ensure_crud_permissions, ensure_default_groups
from app.database import engine, Base
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from app.config import settings
from app.logging_config import RequestLoggingMiddleware, elapsed_ms, setup_logging
from app import cache

setup_logging()

origins = [o.strip().rstrip("/") for o in settings.cors_origins.split(",") if o.strip()]
logger = logging.getLogger(__name__)

# Serverless functions are frozen between requests, so a background loop there
# only burns cold-start time and never actually purges on schedule. Run it only
# in long-lived processes (local dev, uvicorn, containers).
IS_SERVERLESS = bool(os.getenv("VERCEL"))

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Permissions-Policy": "camera=(), microphone=(), geolocation=()",
}

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Uvicorn installs its own handlers after this module is imported, so
    # apply our format again here.
    setup_logging()
    started = time.perf_counter()

    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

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

class SecurityHeadersMiddleware:
    """Add the security headers to every HTTP response.

    Pure ASGI on purpose: BaseHTTPMiddleware runs the route in a child task,
    which stops ContextVar values (the request and user ids used by the
    logger) from flowing back to the outer request-logging middleware.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        # Behind Vercel/nginx/Traefik the app sees http, so trust the proxy header.
        is_https = (
            scope.get("scheme") == "https"
            or Headers(scope=scope).get("x-forwarded-proto", "").split(",")[0].strip() == "https"
        )

        async def send_with_headers(message):
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for header, value in SECURITY_HEADERS.items():
                    headers.setdefault(header, value)
                if is_https:
                    headers.setdefault("Strict-Transport-Security", "max-age=31536000; includeSubDomains")
            await send(message)

        await self.app(scope, receive, send_with_headers)


# Order: the request logger is added last, so it is the outermost layer.
# It adds X-Request-ID, times the whole request and logs one line after the
# response. See docs/LOGGING.md.
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(RequestLoggingMiddleware)

app.include_router(users.router)
app.include_router(auth.router)
app.include_router(chat.router)
app.include_router(messaging.router)