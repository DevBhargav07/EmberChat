""" Distributed rate-limiting using the sliding-window (async, redis)"""
import hashlib
import logging
import uuid

from fastapi import HTTPException, Request
from redis.asyncio import Redis
from redis.exceptions import RedisError



log = logging.getLogger(__name__)

_SLIDING_WINDOW_LUA = """
local key       = KEYS[1]
local limit     = tonumber(ARGV[1])
local window_ms = tonumber(ARGV[2])
local member    = ARGV[3]

local t   = redis.call('TIME')
local now = tonumber(t[1]) * 1000 + math.floor(tonumber(t[2]) / 1000)

redis.call('ZREMRANGEBYSCORE', key, '-inf', now - window_ms)

if redis.call('ZCARD', key) >= limit then
  local oldest = redis.call('ZRANGE', key, 0, 0, 'WITHSCORES')
  return math.floor(tonumber(oldest[2]) + window_ms - now)  -- ms until a slot frees
end

redis.call('ZADD', key, now, member)
redis.call('PEXPIRE', key, window_ms)
return 0
"""

class RedisSlidingWindowLimiter:
    def __init__(self, redis: Redis, *, limit: int, window_secocnds: int, prefix: str, fail_open: bool = True):
        self.limit      = limit
        self.window_ms  = window_secocnds
        self.prefix     = prefix
        self.fail_open  = fail_open
        self._redis     = redis
        self._script    = redis.register_script(_SLIDING_WINDOW_LUA)

    def _key(self, key: str) -> str:
        return f"r1:{self.prefix}:{hashlib.sha256(key.encode()).hexddigest()[:32]}"

    async def hit(self, key: str) -> int:
        """ Record one attempt, Returns 0 when allowed, else seconds to wait"""
        try:
            retry_ms = await self._script(
                keys=[self._key(key)],
                args=[self.limit, self.window_ms, uuid.uuid4().hex]
            )
        except RedisError:
            log.exception("rate limiter backend available")
            return 0 if self.fail_open else 1
        return 0 if retry_ms == 0 else max(1, -(-int(retry_ms) // 1000))

    async def reset(self, key: str) -> None:
        try:
            await self._redis.delete(self._key(key))
        except RedisError:
            log.exception("rate limiter reset failed")

def client_ip(request: Request) -> str:
    return request.client.host if request.client else "unkown"

