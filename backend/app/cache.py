import json
import logging
import time
from datetime import datetime, timezone
from typing import Iterable, List, Optional

from redis.asyncio import Redis

from app.chat_manager import MESSAGE_TTL
from app.config import settings
from app.logging_config import elapsed_ms

logger = logging.getLogger(__name__)

CACHE_SIZE = 100                              # newest messages kept per conversation
LIST_TTL = int(MESSAGE_TTL.total_seconds())   # the list can never outlive its messages
READY_TTL = 600                               # trust the cache for 10 min, then rebuild from the DB
CHAT_LIST_TTL = 60                            # short TTL; writes also clear the user's list at once
PAUSE_AFTER_FAILURE = 30                      # seconds to skip Redis after an error

# No REDIS_URL = no cache. Everything keeps working straight from the database.
_redis: Optional[Redis] = (
    Redis.from_url(
        settings.redis_url,
        decode_responses=True,
        socket_connect_timeout=1.5,   # a slow Redis must never hold up a chat message
        socket_timeout=1.5,
        health_check_interval=30,
        max_connections=10,
        protocol=2,
    )
    if settings.redis_url
    else None
)
_paused_until = 0.0


def _usable() -> bool:
    return _redis is not None and time.monotonic() >= _paused_until


def _pause(reason: str) -> None:
    global _paused_until
    _paused_until = time.monotonic() + PAUSE_AFTER_FAILURE
    logger.warning(
        "cache_paused",
        extra={"seconds": PAUSE_AFTER_FAILURE, "reason": reason},
        exc_info=True,
    )


def _list_key(conversation_id: int) -> str:
    return f"chat:conv:{conversation_id}:recent"


def _ready_key(conversation_id: int) -> str:
    # value "1" = the cache holds CACHE_SIZE messages, so older ones may exist
    # in the database; "0" = the whole conversation fits in the cache.
    return f"chat:conv:{conversation_id}:ready"


def _chat_list_key(user_id: int) -> str:
    return f"chat:user:{user_id}:conversations"


def _dump(message: dict) -> str:
    return json.dumps(message, sort_keys=True, separators=(",", ":"))


def _expires_at(value: str) -> datetime:
    """Parse the stored ISO timestamp into an aware datetime.

    SQLite returns naive datetimes, so the JSON has no zone offset there.
    Compare those as UTC instead of raising naive-vs-aware TypeError.
    """
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)


async def ping() -> bool:
    if _redis is None:
        return False
    try:
        return bool(await _redis.ping())
    except Exception:
        return False


async def close() -> None:
    """Release the Redis connection pool on shutdown.

    The client is created at import time, so without this the pool's sockets
    stay open until the process dies (and tests/dev reloads would leak one
    pool per reload).
    """
    if _redis is None:
        return
    try:
        await _redis.aclose()
    except Exception:
        logger.warning("cache_close_failed", exc_info=True)


async def get_first_page(conversation_id: int, limit: int) -> Optional[dict]:
    """The newest `limit` messages from the cache, or None on a miss / Redis problem."""
    if not _usable():
        return None
    started = time.perf_counter()
    try:
        pipe = _redis.pipeline()
        pipe.get(_ready_key(conversation_id))
        pipe.zrevrange(_list_key(conversation_id), 0, CACHE_SIZE - 1)
        ready, raw = await pipe.execute()
    except Exception:
        _pause("read failed")
        return None

    if ready is None or not raw:
        logger.debug(
            "cache_miss",
            extra={"conversation_id": conversation_id, "duration_ms": elapsed_ms(started)},
        )
        return None

    now = datetime.now(timezone.utc)
    by_id = {}
    try:
        for item in raw:                                   # newest first
            message = json.loads(item)
            if _expires_at(message["expires_at"]) > now:
                by_id.setdefault(message["id"], message)   # also drops accidental duplicates
    except (ValueError, KeyError, TypeError):
        # An old or corrupt entry (for example from an earlier schema) must be
        # a miss, never a 500. Drop the keys so the next read refills from the DB.
        logger.warning(
            "cache_entry_dropped", extra={"conversation_id": conversation_id}, exc_info=True
        )
        try:
            await _redis.delete(_list_key(conversation_id), _ready_key(conversation_id))
        except Exception:
            _pause("cleanup after an unreadable entry failed")
        return None

    items = list(by_id.values())
    if not items:
        logger.debug(
            "cache_miss",
            extra={"conversation_id": conversation_id, "duration_ms": elapsed_ms(started)},
        )
        return None
    logger.debug(
        "cache_hit",
        extra={
            "conversation_id": conversation_id,
            "items": len(items),
            "duration_ms": elapsed_ms(started),
        },
    )

    # ready == "1" means the cache was filled from a full window, so older
    # messages exist in the database even if some cached ones have expired
    # since. Without that flag, a page with more items than asked for is the
    # only proof that older messages exist.
    has_more = len(items) > limit or ready == "1"
    page = list(reversed(items[:limit]))               # oldest first, like the database path
    return {
        "items": page,
        "has_more": has_more,
        "next_cursor": page[0]["id"] if has_more else None,
    }


async def populate(conversation_id: int, newest_first: List[dict], has_more: bool = True) -> None:
    """Fill the cache after reading the newest messages from the database.

    The ready flag is cleared first and set last, so readers never trust a
    half-written list (or a stale snapshot from an earlier fill).
    """
    if not _usable() or not newest_first:
        return
    started = time.perf_counter()
    try:
        key = _list_key(conversation_id)
        ready_key = _ready_key(conversation_id)
        pipe = _redis.pipeline()
        pipe.delete(ready_key)
        pipe.zadd(key, {_dump(m): m["id"] for m in newest_first})
        pipe.zremrangebyrank(key, 0, -(CACHE_SIZE + 1))
        pipe.expire(key, LIST_TTL)
        pipe.set(ready_key, "1" if has_more else "0", ex=READY_TTL)
        await pipe.execute()
    except Exception:
        _pause("populate failed")
        return
    logger.debug(
        "cache_populated",
        extra={
            "conversation_id": conversation_id,
            "items": len(newest_first),
            "duration_ms": elapsed_ms(started),
        },
    )


# ------------------------- per-user chat list -------------------------
# The list is built from three queries in messaging.list_conversations and then
# stored per user for a short time. Every write that changes a list (new message,
# new direct chat, read receipt, delivery receipt) clears the affected users.


async def get_conversations(user_id: int) -> Optional[list]:
    """The cached chat list of one user, or None on a miss / Redis problem."""
    if not _usable():
        return None
    started = time.perf_counter()
    key = _chat_list_key(user_id)
    try:
        raw = await _redis.get(key)
    except Exception:
        _pause("chat list read failed")
        return None
    if raw is None:
        logger.debug("chat_list_cache_miss", extra={"duration_ms": elapsed_ms(started)})
        return None
    try:
        conversations = json.loads(raw)
        if not isinstance(conversations, list):
            raise ValueError("cached chat list is not a list")
    except (ValueError, TypeError):
        logger.warning("chat_list_cache_dropped", exc_info=True)
        try:
            await _redis.delete(key)
        except Exception:
            _pause("cleanup after an unreadable chat list failed")
        return None
    logger.debug(
        "chat_list_cache_hit",
        extra={"items": len(conversations), "duration_ms": elapsed_ms(started)},
    )
    return conversations


async def set_conversations(user_id: int, conversations: List[dict]) -> None:
    """Store one user's chat list (already JSON-ready dicts)."""
    if not _usable():
        return
    started = time.perf_counter()
    try:
        await _redis.set(_chat_list_key(user_id), json.dumps(conversations), ex=CHAT_LIST_TTL)
    except Exception:
        _pause("chat list write failed")
        return
    logger.debug(
        "chat_list_cache_stored",
        extra={"items": len(conversations), "duration_ms": elapsed_ms(started)},
    )


async def invalidate_conversations(user_ids: Iterable[int]) -> None:
    """Drop the cached chat lists of the given users after a change."""
    if not _usable():
        return
    keys = [_chat_list_key(user_id) for user_id in set(user_ids)]
    if not keys:
        return
    started = time.perf_counter()
    try:
        await _redis.delete(*keys)
    except Exception:
        _pause("chat list invalidate failed")
        return
    logger.debug(
        "chat_list_cache_invalidated",
        extra={"users": len(keys), "duration_ms": elapsed_ms(started)},
    )


async def add_message(message: dict) -> None:
    """Call right after a message is saved. Always adds; the ready flag decides if reads trust it."""
    if not _usable():
        return
    started = time.perf_counter()
    try:
        key = _list_key(message["conversation_id"])
        pipe = _redis.pipeline()
        pipe.zadd(key, {_dump(message): message["id"]})
        pipe.zremrangebyrank(key, 0, -(CACHE_SIZE + 1))
        pipe.expire(key, LIST_TTL)
        await pipe.execute()
    except Exception:
        _pause("write failed")
        return
    logger.debug(
        "cache_message_added",
        extra={
            "conversation_id": message["conversation_id"],
            "duration_ms": elapsed_ms(started),
        },
    )
