import os
import logging
import asyncio
from contextlib import asynccontextmanager, suppress
from fastapi import FastAPI, Request
from app.routers import users, chat, messaging
from app.chat_manager import purge_expired_messages
from app.auth import auth
from app.auth.permissions import ensure_crud_permissions, ensure_default_groups
from app.database import engine, Base
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from app.config import settings
from app import cache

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
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    from app.database import AsyncSessionLocal
    async with AsyncSessionLocal() as session:
        await ensure_crud_permissions(session)
        await ensure_default_groups(session)

    status = "connected" if await cache.ping() else "off (no REDIS, or unreachable)"
    logging.getLogger("uvicorn.error").info("Redis cache: %s", status)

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

@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    for header, value in SECURITY_HEADERS.items():
        response.headers.setdefault(header, value)
    # Behind Vercel/nginx/Traefik the app sees http, so trust the proxy header.
    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").split(",")[0].strip() == "https"
    )
    if is_https:
        response.headers.setdefault(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )
    return response


app.include_router(users.router)
app.include_router(auth.router)
app.include_router(chat.router)
app.include_router(messaging.router)