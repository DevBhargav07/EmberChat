import asyncio
import logging
import time
import uuid
from collections import deque
from typing import List, Optional
from datetime import datetime, timezone
from typing_extensions import Annotated

from fastapi import Depends, APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect, status
import jwt
from sqlalchemy import and_, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, aliased

from app import cache
from app.auth.auth import (
    ALGORITHM,
    SECRET_KEY,
    WS_TICKET_EXPIRE_SECONDS,
    WS_TICKET_SCOPE,
    create_ws_ticket,
)
from app.auth.permissions import IsAuthenticated, check_permission
from app.config import settings
from app.logging_config import request_id_var, user_id_var
from app.models import ( Conversation, ConversationMember, Message, User, UserRegion, VisibilityLevel )
from app.chat_manager import MESSAGE_TTL, manager
from app.database import get_async_session, AsyncSessionLocal
from app.schemas import ChatUserOut, MessageOut, ConversationOut, OpenDirectRequest, MessagePage
from app.paginations import CursorPage
from app.services.message_services import get_conversation_messages

router = APIRouter(prefix="/chat", tags=["chat"])

session_dependency = Annotated[AsyncSession, Depends(get_async_session)]

logger = logging.getLogger(__name__)

# Browser origins allowed to open the chat socket. Compared against the
# WebSocket handshake's Origin header to stop other sites from opening a
# socket with a stolen ticket.
ALLOWED_ORIGINS = {
    o.strip().rstrip("/") for o in settings.cors_origins.split(",") if o.strip()
}

# A socket that never sends anything is still a live connection and a live
# user dict entry. Close idle sockets so abandoned tabs cannot pin memory.
WS_IDLE_TIMEOUT_SECONDS = 90
# Client-to-server frame budget, so one socket cannot flood the database.
WS_MAX_FRAMES_PER_MINUTE = 120

def _now() -> datetime:
    return datetime.now(timezone.utc)


#---------------------------------- helpers ----------------------------------------

async def _discoverable_stmt(session: AsyncSession, me):
    """Users that 'me' is allowed to see: visibility 'everyone', or visibility
    'region' with atleast one region in common with me"""
    my_region_ids = (
        await session.scalars(select(UserRegion.region_id).where(UserRegion.user_id == me.id))
    ).all()

    visible = User.visibility == VisibilityLevel.everyone

    if my_region_ids:
        users_in_my_regions = select(UserRegion.user_id).where(
            UserRegion.region_id.in_(my_region_ids)
        )
        visible = or_(
            visible,
            and_(User.visibility == VisibilityLevel.region, User.id.in_(users_in_my_regions)),
        )
    return select(User).where(User.id != me.id, User.is_active.is_(True), visible)

async def _find_direct_conversation_id(session: AsyncSession, user_a: int, user_b: int):
    m1 = aliased(ConversationMember)
    m2 = aliased(ConversationMember)

    stmt = (
        select(Conversation.id)
        .join(m1, m1.conversation_id == Conversation.id)
        .join(m2, m2.conversation_id == Conversation.id)
        .where(Conversation.type == "direct", m1.user_id == user_a, m2.user_id == user_b)
    )
    return await session.scalar(stmt)

async def _require_member(session: AsyncSession, conversation_id: int, user_id: int):
    member = await session.get(ConversationMember, (conversation_id, user_id))
    if not member:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    return member

def _conversation_payload(conv: Conversation, other: User, last, unread: Optional[int], other_last_read_at):
    return {
        "id": conv.id,
        "type": conv.type,
        "other_user": {"id": other.id, "username": other.username},
        "last_message": last,
        "unread_count": unread or 0,
        "other_last_read_at": other_last_read_at,
        "_sort_key": last.sent_at if last else conv.created_at,
    }


async def _conversation_out(session: AsyncSession, conv: Optional[Conversation], me_id: int):
    """Builds the dict for ONE conversation. conv.members (and each
    member's user) must already be loaded."""
    now = _now()
    # The conversation can be gone between commit and reload (concurrent
    # delete), and returning None here used to be a 500 from the response model.
    if conv is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    my_member = next((m for m in conv.members if m.user_id == me_id), None)
    other_member = next((m for m in conv.members if m.user_id != me_id), None)
    other = other_member.user if other_member else None

    if my_member is None or other is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Conversation not found")
    
    last = await session.scalar(
        select(Message)
        .where(Message.conversation_id == conv.id, Message.expires_at > now)
        .order_by(Message.sent_at.desc())
        .limit(1)
    )

    unread_stmt = select(func.count(Message.id)).where(
        Message.conversation_id == conv.id,
        Message.sender_id != me_id,
        Message.expires_at > now,
    )

    if my_member.last_read_at:
        unread_stmt = unread_stmt.where(Message.sent_at > my_member.last_read_at)
    unread = await session.scalar(unread_stmt)

    return _conversation_payload(conv, other, last, unread, other_member.last_read_at)

async def _load_conversation(session: AsyncSession, conversation_id: int):
    stmt = (
        select(Conversation)
        .where(Conversation.id == conversation_id)
        .options(selectinload(Conversation.members).selectinload(ConversationMember.user))
        .execution_options(populate_existing=True)
    )
    return await session.scalar(stmt)

#------------------------- API ---------------------------------------------

@router.get("/users", response_model=List[ChatUserOut])
async def list_chat_users(
    session: session_dependency,
    current_user= Depends(IsAuthenticated()),
):
    stmt = await _discoverable_stmt(session, current_user)
    result = await session.scalars(stmt.order_by(User.username))
    return result.all()

@router.get("/conversations", response_model=List[ConversationOut])
async def list_conversations(
    session: session_dependency,
    current_user = Depends(IsAuthenticated()),
):
    """The chat list in exactly three queries, no matter how many chats.

    Before: one query for the conversations plus two per conversation
    (last message + unread count), i.e. 2N+1 round trips.
    """
    me_id = current_user.id
    now = _now()
    me_member = aliased(ConversationMember)
    other_member = aliased(ConversationMember)
    other_user = aliased(User)

    # 1. Conversations + the other participant + both read timestamps.
    rows = (await session.execute(
        select(
            Conversation,
            me_member.last_read_at,
            other_member.last_read_at,
            other_user,
        )
        .join(me_member, and_(
            me_member.conversation_id == Conversation.id,
            me_member.user_id == me_id,
        ))
        .join(other_member, and_(
            other_member.conversation_id == Conversation.id,
            other_member.user_id != me_id,
        ))
        .join(other_user, other_user.id == other_member.user_id)
    )).all()

    if not rows:
        return []

    conv_ids = [row[0].id for row in rows]

    # 2. The newest live message of every conversation, in one pass
    # (window function: works on Postgres and SQLite alike).
    ranked = (
        select(
            Message.id.label("message_id"),
            func.row_number().over(
                partition_by=Message.conversation_id,
                order_by=(Message.sent_at.desc(), Message.id.desc()),
            ).label("rn"),
        )
        .where(Message.conversation_id.in_(conv_ids), Message.expires_at > now)
        .subquery()
    )
    last_messages = (await session.scalars(
        select(Message)
        .join(ranked, Message.id == ranked.c.message_id)
        .where(ranked.c.rn == 1)
    )).all()
    last_by_conv = {m.conversation_id: m for m in last_messages}

    # 3. Unread counters, each conversation measured against its own last_read_at.
    unread_member = aliased(ConversationMember)
    unread_rows = (await session.execute(
        select(Message.conversation_id, func.count(Message.id))
        .join(unread_member, and_(
            unread_member.conversation_id == Message.conversation_id,
            unread_member.user_id == me_id,
        ))
        .where(
            Message.conversation_id.in_(conv_ids),
            Message.sender_id != me_id,
            Message.expires_at > now,
            or_(
                unread_member.last_read_at.is_(None),
                Message.sent_at > unread_member.last_read_at,
            ),
        )
        .group_by(Message.conversation_id)
    )).all()
    unread_by_conv = dict(unread_rows)

    payload = [
        _conversation_payload(
            conv,
            other,
            last_by_conv.get(conv.id),
            unread_by_conv.get(conv.id),
            other_read,
        )
        for conv, _my_read, other_read, other in rows
    ]
    payload.sort(key=lambda r: r["_sort_key"], reverse=True)
    return payload

@router.post("/conversations/direct", response_model=ConversationOut)
async def open_direct_conversation(
    payload: OpenDirectRequest,
    session: session_dependency,
    current_user=Depends(IsAuthenticated()),
):
    if payload.user_id == current_user.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot chat with yourself")

    existing_id = await _find_direct_conversation_id(session, current_user.id, payload.user_id)

    if existing_id is None:
        # Creating a NEW chat: the other person must be visible to me,
        # and I need the start_chat permission (superusers pass automatically).
        discoverable = await _discoverable_stmt(session, current_user)
        target = await session.scalar(discoverable.where(User.id == payload.user_id))
        if not target:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

        if not await check_permission(current_user, "start_chat", session):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="You don't have permission to start new chats",
            )

        conv = Conversation(type="direct")
        conv.members = [
            ConversationMember(user_id=current_user.id),
            ConversationMember(user_id=target.id),
        ]
        session.add(conv)
        await session.commit()
        existing_id = conv.id

    conv = await _load_conversation(session, existing_id)
    return await _conversation_out(session, conv, current_user.id)


@router.get("/conversations/{conversation_id}/messages", response_model=MessagePage)
async def get_messages(
    conversation_id: int,
    session: session_dependency,
    current_user=Depends(IsAuthenticated()),
    before: Optional[int] = Query(None, ge=1),
    limit: int = Query(30, ge=1, le=100),
):
    await _require_member(session, conversation_id, current_user.id)

    if before is None:
        cached = await cache.get_first_page(conversation_id, limit)
        if cached is not None:
            return cached

    stmt = (
        select(Message)
        .where(Message.conversation_id == conversation_id, Message.expires_at > _now())
        .order_by(Message.sent_at.desc())
    )

    if before is not None:
        stmt = stmt.where(Message.id < before)

    fetch = cache.CACHE_SIZE if before is None else limit + 1
    rows = (await session.scalars(stmt.limit(fetch))).all()

    if before is None:
        await cache.populate(
            conversation_id,
            [MessageOut.model_validate(r).model_dump(mode="json") for r in rows],
            # A full window means the database may hold older messages.
            has_more=len(rows) >= cache.CACHE_SIZE,
        )
        has_more = len(rows) > limit or len(rows) >= cache.CACHE_SIZE
    else:
        has_more = len(rows) > limit
    # has_more = len(rows) > limit
    page = list(reversed(rows[:limit]))
    # newest_first = (await session.scalars(stmt)).all()
    # return list(reversed(newest_first))  # oldest first for display
    return {
        "items": page,
        "has_more": has_more,
        "next_cursor": page[0].id if has_more and page else None
    }


@router.post("/conversations/{conversation_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_read(
    conversation_id: int,
    session: session_dependency,
    current_user=Depends(IsAuthenticated()),
):
    member = await _require_member(session, conversation_id, current_user.id)
    member.last_read_at = _now()
    await session.commit()

@router.get("/{conversation_id}/messages", response_model=CursorPage[MessageOut])
async def list_messages(
    conversation_id: int,
    db: session_dependency,
    limit: int = Query(default=30, ge=1, le=100),
    cursor: str | None = Query(default=None),
    current_user=Depends(IsAuthenticated()),
):
    await _require_member(db, conversation_id, current_user.id)

    try:
        return await get_conversation_messages(
            db=db,
            conversation_id=conversation_id,
            limit=limit,
            cursor=cursor,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc

# ----------------------------- WebSocket -----------------------------------

@router.post("/ws-ticket")
async def create_chat_ticket(current_user=Depends(IsAuthenticated())):
    """Trade a normal Bearer token for a 30-second, single-purpose socket ticket.

    Browsers cannot set an Authorization header on a WebSocket, so the socket
    needs *something* in the URL. A short-lived ticket means the long-lived
    access token never ends up in URLs, proxy logs or the browser history.
    """
    return {
        "ticket": create_ws_ticket(current_user.id),
        "expires_in": WS_TICKET_EXPIRE_SECONDS,
    }


def _origin_allowed(origin: Optional[str]) -> bool:
    if not origin:
        return True  # non-browser client (no Origin header to check)
    return origin.rstrip("/") in ALLOWED_ORIGINS


async def _user_from_ticket(ticket: str, session: AsyncSession):
    try:
        payload = jwt.decode(ticket, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.InvalidTokenError:
        return None
    if payload.get("scope") != WS_TICKET_SCOPE:
        return None  # a normal access token is not a ticket
    try:
        user_id = int(payload.get("sub"))
    except (TypeError, ValueError):
        return None
    return await session.get(User, user_id)


@router.websocket("/ws")
async def chat_websocket(websocket: WebSocket, ticket: str = Query(...)):
    # A socket is not an HTTP request, so it gets its own trace id. Every log
    # line of this connection shares it.
    request_id_var.set(f"ws-{uuid.uuid4().hex[:16]}")
    connected_at = time.perf_counter()

    # Only same-site pages may open the socket, and only with a fresh ticket.
    if not _origin_allowed(websocket.headers.get("origin")):
        logger.warning("ws_rejected", extra={"reason": "forbidden_origin"})
        await websocket.accept()
        await websocket.close(code=4403)  # forbidden origin
        return

    async with AsyncSessionLocal() as session:
        user = await _user_from_ticket(ticket, session)

    if not user or not user.is_active:
        logger.warning("ws_rejected", extra={"reason": "invalid_ticket"})
        await websocket.accept()
        await websocket.close(code=4401)  # custom code: "unauthorized", frontend won't retry
        return

    user_id = user.id
    user_id_var.set(user_id)
    await manager.connect(user_id, websocket)
    logger.info("ws_connected")

    # Per-connection frame budget (a deque of timestamps, dropped with the socket).
    frame_times: deque = deque()
    frames_received = 0

    try:
        while True:
            try:
                data = await asyncio.wait_for(
                    websocket.receive_json(), timeout=WS_IDLE_TIMEOUT_SECONDS
                )
            except asyncio.TimeoutError:
                logger.info("Closing idle websocket for user %s", user_id)
                await websocket.close(code=1000)
                break
            except ValueError:
                data = None  # malformed frame: ignored, but still counted below

            # Count every frame, valid or not. Otherwise a stream of garbage
            # JSON kept a socket busy without ever reaching the frame budget.
            frames_received += 1
            now_frame = time.monotonic()
            while frame_times and frame_times[0] < now_frame - 60:
                frame_times.popleft()
            if len(frame_times) >= WS_MAX_FRAMES_PER_MINUTE:
                await websocket.send_json(
                    {"type": "error", "detail": "You are sending messages too fast"}
                )
                continue
            frame_times.append(now_frame)

            if not isinstance(data, dict) or data.get("type") != "message":
                continue

            conversation_id = data.get("conversation_id")
            content = (data.get("content") or "").strip()[:4000]
            if not content or not isinstance(conversation_id, int) or conversation_id <= 0:
                continue

            save_started = time.perf_counter()
            try:
                async with AsyncSessionLocal() as session:
                    member_ids = (
                        await session.scalars(
                            select(ConversationMember.user_id).where(
                                ConversationMember.conversation_id == conversation_id
                            )
                        )
                    ).all()

                    if user_id not in member_ids:
                        await websocket.send_json(
                            {"type": "error", "detail": "You are not in this conversation"}
                        )
                        continue

                    now = _now()
                    message = Message(
                        conversation_id=conversation_id,
                        sender_id=user_id,
                        content=content,
                        sent_at=now,
                        expires_at=now + MESSAGE_TTL,
                    )
                    session.add(message)
                    await session.commit()
                    await session.refresh(message)
                    out = {
                        "type": "message",
                        "message": MessageOut.model_validate(message).model_dump(mode="json"),
                    }
            except Exception:
                logger.exception("Failed to save chat message")
                await websocket.send_json({"type": "error", "detail": "Message could not be sent"})
                continue
            logger.debug(
                "ws_message_saved",
                extra={
                    "conversation_id": conversation_id,
                    "duration_ms": round((time.perf_counter() - save_started) * 1000, 2),
                },
            )
            await cache.add_message(out["message"])
            # Send to everyone in the conversation, including the sender, so all
            # of the sender's open tabs stay in sync.
            for member_id in member_ids:
                await manager.send_to_user(member_id, out)

    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect(user_id, websocket)
        logger.info(
            "ws_disconnected",
            extra={
                "seconds": round(time.perf_counter() - connected_at, 2),
                "frames": frames_received,
            },
        )