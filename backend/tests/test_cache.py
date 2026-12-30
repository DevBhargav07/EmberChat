"""Tests for the Redis message cache in app/cache.py.

Every other test runs with REDIS_URL empty, so the cache is always a miss and
the database path is all that gets exercised. These tests drive the real cache
code: through fakeredis by default, or against a real Redis server when
CACHE_TEST_REDIS=1 and REDIS_URL points at it (the CI cache job does that).
"""

import json
import os
import time
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone

import fakeredis.aioredis
import pytest
from redis.asyncio import Redis

from app import cache
from app.config import settings
from test_app import auth_headers, new_user, promote_to_superuser, run_sql

LIVE_REDIS = bool(settings.redis_url) and os.getenv("CACHE_TEST_REDIS") == "1"


@pytest.fixture
def anyio_backend():
    # The suite is asyncio-only; keep anyio from also running trio.
    return "asyncio"


@asynccontextmanager
async def redis_cache():
    """Give the module a working client, and reset its state before and after.

    A real Redis is flushed, so only point REDIS_URL at a database you can
    throw away when CACHE_TEST_REDIS=1 is set.
    """
    original = cache._redis
    cache._paused_until = 0.0

    if LIVE_REDIS:
        # pytest-anyio gives every test a new event loop. A fresh client per
        # test means no pooled socket from another loop (the app's lifespan
        # ping uses the module client in TestClient's loop) is reused here.
        created = Redis.from_url(settings.redis_url, decode_responses=True)
    else:
        created = fakeredis.aioredis.FakeRedis(decode_responses=True)
    cache._redis = created
    client = created

    try:
        await client.flushdb()
        yield client
    finally:
        cache._paused_until = 0.0
        cache._redis = original
        if LIVE_REDIS:
            await client.flushdb()
            await client.connection_pool.disconnect()
        await created.aclose()


def message(message_id: int, conversation_id: int = 1, seconds_left: int = 3600) -> dict:
    """A dict shaped like MessageOut.model_dump(mode="json")."""
    now = datetime.now(timezone.utc)
    return {
        "id": message_id,
        "conversation_id": conversation_id,
        "sender_id": 1,
        "content": f"message {message_id}",
        "sent_at": (now - timedelta(minutes=1)).isoformat(),
        "expires_at": (now + timedelta(seconds=seconds_left)).isoformat(),
    }


# ------------------------------------------------------------------ unit level


@pytest.mark.anyio
async def test_populate_then_read_returns_oldest_first_page():
    async with redis_cache():
        # populate() takes newest first, like the database query.
        await cache.populate(1, [message(3), message(2), message(1)], has_more=False)

        page = await cache.get_first_page(1, 10)

        assert [m["id"] for m in page["items"]] == [1, 2, 3]
        assert page["has_more"] is False
        assert page["next_cursor"] is None


@pytest.mark.anyio
async def test_read_misses_without_a_ready_flag():
    """A message added to an empty cache must not be served as the whole chat."""
    async with redis_cache():
        await cache.add_message(message(1))
        assert await cache.get_first_page(1, 10) is None


@pytest.mark.anyio
async def test_added_message_appears_in_the_next_page():
    async with redis_cache():
        await cache.populate(1, [message(2), message(1)], has_more=False)
        await cache.add_message(message(3))

        page = await cache.get_first_page(1, 10)

        assert [m["id"] for m in page["items"]] == [1, 2, 3]
        assert page["has_more"] is False


@pytest.mark.anyio
async def test_expired_message_is_hidden():
    async with redis_cache():
        await cache.populate(
            1, [message(2), message(1, seconds_left=-60)], has_more=False
        )

        page = await cache.get_first_page(1, 10)

        assert [m["id"] for m in page["items"]] == [2]


@pytest.mark.anyio
async def test_has_more_stays_true_when_a_cached_entry_expires():
    """ready == "1" means the database holds older messages than the window.

    If one cached entry drops out (its TTL ran out), the page is no longer full,
    but the cursor must still be offered or the older messages become
    unreachable.
    """
    async with redis_cache() as client:
        window = [message(i) for i in range(cache.CACHE_SIZE, 0, -1)]
        await cache.populate(1, window, has_more=True)
        await client.zrem(cache._list_key(1), cache._dump(window[0]))

        page = await cache.get_first_page(1, 10)

        assert len(page["items"]) == 10
        assert page["has_more"] is True
        assert page["next_cursor"] == page["items"][0]["id"]


@pytest.mark.anyio
async def test_partial_page_offers_a_cursor():
    async with redis_cache():
        await cache.populate(1, [message(2), message(1)], has_more=False)
        page = await cache.get_first_page(1, 1)

        assert [m["id"] for m in page["items"]] == [2]
        assert page["has_more"] is True  # one item left over, so offer the cursor


@pytest.mark.anyio
async def test_naive_timestamp_is_treated_as_utc():
    """SQLite returns datetimes without a zone; comparing them must not raise."""
    async with redis_cache():
        naive = message(1)
        naive["expires_at"] = naive["expires_at"].replace("+00:00", "")
        await cache.populate(1, [naive], has_more=False)

        page = await cache.get_first_page(1, 10)

        assert page is not None
        assert page["items"][0]["id"] == 1


@pytest.mark.anyio
async def test_unreadable_entry_is_a_miss_and_is_cleared():
    async with redis_cache() as client:
        await client.zadd(cache._list_key(1), {"this is not json": 1})
        await client.set(cache._ready_key(1), "1")

        assert await cache.get_first_page(1, 10) is None
        # The bad keys are gone, so the next read refills from the database.
        assert await client.zcard(cache._list_key(1)) == 0
        assert await client.get(cache._ready_key(1)) is None


@pytest.mark.anyio
async def test_redis_failure_is_a_miss_and_pauses_the_cache():
    class BrokenRedis:
        def pipeline(self):
            raise ConnectionError("redis is down")

    async with redis_cache():
        original = cache._redis
        cache._redis = BrokenRedis()
        try:
            assert await cache.get_first_page(1, 10) is None
            assert cache._paused_until > time.monotonic()
            # Writes must fail silently too: a dead cache cannot break chat.
            await cache.add_message(message(1))
            await cache.populate(1, [message(1)])
        finally:
            cache._redis = original


# ------------------------------------------------------- through the API route


def test_route_serves_the_first_page_from_the_cache(client, monkeypatch):
    """The second GET must come from Redis, not from the database."""
    monkeypatch.setattr(cache, "_redis", fakeredis.aioredis.FakeRedis(decode_responses=True))
    monkeypatch.setattr(cache, "_paused_until", 0.0)

    _, alice = new_user(client)
    promote_to_superuser(alice["user_id"])
    client.put(
        "/chat/me/visibility",
        headers=auth_headers(alice["access_token"]),
        json={"visibility": "everyone", "region_ids": []},
    )
    _, bob = new_user(client)
    client.put(
        "/chat/me/visibility",
        headers=auth_headers(bob["access_token"]),
        json={"visibility": "everyone", "region_ids": []},
    )
    conversation_id = client.post(
        "/chat/conversations/direct",
        headers=auth_headers(alice["access_token"]),
        json={"user_id": bob["user_id"]},
    ).json()["id"]

    ticket = client.post(
        "/chat/ws-ticket", headers=auth_headers(alice["access_token"])
    ).json()["ticket"]
    with client.websocket_connect(f"/chat/ws?ticket={ticket}") as ws:
        ws.send_json(
            {"type": "message", "conversation_id": conversation_id, "content": "cached hello"}
        )
        assert ws.receive_json()["type"] == "message"

    path = f"/chat/conversations/{conversation_id}/messages"
    first = client.get(path, headers=auth_headers(alice["access_token"]), params={"limit": 10})
    assert first.status_code == 200
    assert [m["content"] for m in first.json()["items"]] == ["cached hello"]
    assert first.json()["has_more"] is False

    # Remove the rows: only the cache can still answer this request.
    run_sql("DELETE FROM messages WHERE conversation_id = :id", id=conversation_id)

    second = client.get(path, headers=auth_headers(alice["access_token"]), params={"limit": 10})
    assert second.status_code == 200
    assert [m["content"] for m in second.json()["items"]] == ["cached hello"]
    assert second.json()["items"][0]["id"] == first.json()["items"][0]["id"]


# ------------------------------------------------------- per-user chat list


@pytest.mark.anyio
async def test_chat_list_cache_is_per_user_and_can_be_cleared():
    async with redis_cache():
        await cache.set_conversations(7, [{"id": 1}, {"id": 2}])

        assert await cache.get_conversations(7) == [{"id": 1}, {"id": 2}]
        assert await cache.get_conversations(8) is None

        await cache.invalidate_conversations([7])
        assert await cache.get_conversations(7) is None


@pytest.mark.anyio
async def test_bad_chat_list_entry_is_a_miss_and_is_cleared():
    async with redis_cache() as client:
        key = cache._chat_list_key(7)
        await client.set(key, "not json")

        assert await cache.get_conversations(7) is None
        assert await client.get(key) is None


@pytest.mark.anyio
async def test_route_caches_chat_list_and_clears_it_on_change(client, monkeypatch):
    fake = fakeredis.aioredis.FakeRedis(decode_responses=True)
    monkeypatch.setattr(cache, "_redis", fake)
    monkeypatch.setattr(cache, "_paused_until", 0.0)

    _, alice = new_user(client)
    promote_to_superuser(alice["user_id"])
    client.put(
        "/chat/me/visibility",
        headers=auth_headers(alice["access_token"]),
        json={"visibility": "everyone", "region_ids": []},
    )
    _, bob = new_user(client)
    client.put(
        "/chat/me/visibility",
        headers=auth_headers(bob["access_token"]),
        json={"visibility": "everyone", "region_ids": []},
    )
    conversation_id = client.post(
        "/chat/conversations/direct",
        headers=auth_headers(alice["access_token"]),
        json={"user_id": bob["user_id"]},
    ).json()["id"]

    path = "/chat/conversations"
    first = client.get(path, headers=auth_headers(alice["access_token"]))
    assert first.status_code == 200
    assert [c["id"] for c in first.json()] == [conversation_id]

    key = cache._chat_list_key(alice["user_id"])
    assert await fake.get(key) is not None
    assert await fake.get(cache._chat_list_key(bob["user_id"])) is None

    # Prove the next read comes from Redis: put a marker entry in the cache.
    marker = [
        {
            "id": 987654,
            "type": "direct",
            "other_user": {"id": 1, "username": "cached-user"},
            "last_message": None,
            "unread_count": 0,
            "other_last_delivered_at": None,
            "other_last_read_at": None,
        }
    ]
    await fake.set(key, json.dumps(marker), ex=cache.CHAT_LIST_TTL)
    second = client.get(path, headers=auth_headers(alice["access_token"]))
    assert second.json()[0]["other_user"]["username"] == "cached-user"

    # A new message clears the list for both members.
    ticket = client.post(
        "/chat/ws-ticket", headers=auth_headers(alice["access_token"])
    ).json()["ticket"]
    with client.websocket_connect(f"/chat/ws?ticket={ticket}") as ws:
        ws.send_json(
            {"type": "message", "conversation_id": conversation_id, "content": "new message"}
        )
        assert ws.receive_json()["type"] == "message"
    assert await fake.get(key) is None

    # A read receipt clears it again, because other_last_read_at changes.
    assert client.get(path, headers=auth_headers(alice["access_token"])).status_code == 200
    assert await fake.get(key) is not None
    assert (
        client.post(
            f"/chat/conversations/{conversation_id}/read",
            headers=auth_headers(bob["access_token"]),
        ).status_code
        == 204
    )
    assert await fake.get(key) is None
