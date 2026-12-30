import asyncio
import logging
import time
from datetime import datetime, timedelta, timezone
from typing import Dict, Iterable, List, Set

from fastapi import WebSocket
from sqlalchemy import delete

from app.database import AsyncSessionLocal
from app.logging_config import elapsed_ms
from app.models import Message

logger = logging.getLogger(__name__)

# The ONE place that decides how long messages live. Changing this value
# (or making it per-conversation later) is all it takes.
MESSAGE_TTL = timedelta(hours=24)


class ConnectionManager:
    """Keeps track of which WebSocket connections belong to which user.
    One user can have several (multiple tabs/devices)."""

    def __init__(self):
        self.active: Dict[int, Set[WebSocket]] = {}

    async def connect(self, user_id: int, websocket: WebSocket):
        await websocket.accept()
        self.active.setdefault(user_id, set()).add(websocket)

    def disconnect(self, user_id: int, websocket: WebSocket):
        connections = self.active.get(user_id)
        if connections:
            connections.discard(websocket)
            if not connections:
                del self.active[user_id]

    async def send_to_user(self, user_id: int, payload: Dict) -> bool:
        """Send to every open socket of one user. True when at least one got it."""
        delivered = False
        for websocket in list(self.active.get(user_id, [])):
            try:
                await websocket.send_json(payload)
                delivered = True
            except Exception:
                self.disconnect(user_id, websocket)
        return delivered

    async def send_to_users(self, user_ids: Iterable[int], payload: Dict) -> List[int]:
        """Send one event to several users; return the ids that were reached."""
        reached = []
        for user_id in user_ids:
            if await self.send_to_user(user_id, payload):
                reached.append(user_id)
        return reached

manager = ConnectionManager()


async def purge_expired_messages(interval_seconds: int = 3600):
    """Background loop that physically deletes expired messages.
    Reads already hide expired messages instantly (see messaging.py),
    this just keeps the table from growing forever."""
    while True:
        try:
            started = time.perf_counter()
            async with AsyncSessionLocal() as session:
                result = await session.execute(
                    delete(Message).where(Message.expires_at <= datetime.now(timezone.utc))
                )
                await session.commit()
            deleted = result.rowcount or 0
            log = logger.info if deleted else logger.debug
            log(
                "purged_expired_messages",
                extra={"deleted": deleted, "duration_ms": elapsed_ms(started)},
            )
        except Exception:
            logger.exception("purge_expired_messages_failed")
        await asyncio.sleep(interval_seconds)
