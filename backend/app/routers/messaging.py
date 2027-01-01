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
from sqlalchemy import and_, false, func, or_, select, update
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
from app.logging_config import elapsed_ms, request_id_var, user_id_var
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
    """Users that 'me' can see in People: only users that messages are allowed with.

    - Hidden users see only public users (sending stays blocked until they
      choose Everyone or Regional visibility).
    - Regional users see only regional users who share at least one region.
    - Public (Everyone) users see other public users, and regional users only
      when they share a region (Everyone normally clears regions).
    """
    if me.visibility == VisibilityLevel.nobody:
        return select(User).where(
            User.id != me.id,
            User.is_active.is_(True),
            User.visibility == VisibilityLevel.everyone,
        )

    my_region_ids = (
        await session.scalars(select(UserRegion.region_id).where(UserRegion.user_id == me.id))
    ).all()

    shared_region_users = None
    if my_region_ids:
        shared_region_users = select(UserRegion.user_id).where(
            UserRegion.region_id.in_(my_region_ids)
        )

    if me.visibility == VisibilityLevel.everyone:
        visible = User.visibility == VisibilityLevel.everyone
        if shared_region_users is not None:
            visible = or_(
                visible,
                and_(
                    User.visibility == VisibilityLevel.region,
                    User.id.in_(shared_region_users),
                ),
            )
    elif shared_region_users is None:
        visible = false()
    else:
        visible = and_(
            User.visibility == VisibilityLevel.region,
            User.id.in_(shared_region_users),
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

async def _member_ids(session: AsyncSession, conversation_id: int) -> list[int]:
    return list(
        (
            await session.scalars(
                select(ConversationMember.user_id).where(
                    ConversationMember.conversation_id == conversation_id
                )
            )
        ).all()
    )

SEND_BLOCKED_REASON = (
    "Visibility or region settings do not match. "
    "Both users must match before messages can be sent."
)


def _block_reason(
    me: User,
    other: User,
    my_region_ids: set[int],
    other_region_ids: set[int],
) -> Optional[str]:
    """Why messages between the two users are blocked, or None if they can send.

    - A hidden (nobody) user cannot send or receive.
    - A regional user can send and receive only with users in a shared region.
      The other user's Everyone (public) visibility does not skip this check.
    - Two Everyone (public) users can always chat with each other.
    """
    if me.visibility == VisibilityLevel.nobody:
        return (
            "Your profile is hidden. Choose Everyone or Regional visibility "
            "to send messages."
        )
    if other.visibility == VisibilityLevel.nobody:
        return (
            f"{other.username} has hidden their profile, "
            "so messages cannot be sent right now."
        )
    shared_region = my_region_ids & other_region_ids
    if me.visibility == VisibilityLevel.region and not shared_region:
        if other.visibility == VisibilityLevel.everyone:
            return (
                f"You are visible only in your regions, and {other.username} "
                "is visible to Everyone. Messages need a shared region."
            )
        return (
            f"Your regions do not match {other.username}'s regions. "
            "Add a shared region to send messages."
        )
    if other.visibility == VisibilityLevel.region and not shared_region:
        if me.visibility == VisibilityLevel.everyone:
            return (
                f"{other.username} accepts messages only from their regions, "
                "and you are visible to Everyone. Switch to Regional and add a shared region to send messages."
            )
        return (
            f"{other.username} accepts messages only from their regions, "
            "and your regions do not match. Add a shared region to send messages."
        )
    return None


def _users_aligned(
    me: User, other: User, my_region_ids: set[int], other_region_ids: set[int]
) -> bool:
    """True when the two users can send messages to each other."""
    return _block_reason(me, other, my_region_ids, other_region_ids) is None


async def _region_ids_for_users(
    session: AsyncSession, user_ids: list[int] | set[int]
) -> dict[int, set[int]]:
    ids = set(user_ids)
    result: dict[int, set[int]] = {user_id: set() for user_id in ids}
    if not ids:
        return result
    rows = await session.execute(
        select(UserRegion.user_id, UserRegion.region_id).where(UserRegion.user_id.in_(ids))
    )
    for user_id, region_id in rows.all():
        result[user_id].add(region_id)
    return result


def _conversation_payload(
    conv: Conversation,
    other: User,
    last: Optional[Message],
    unread: Optional[int],
    other_last_read_at,
    other_last_delivered_at,
    block_reason: Optional[str] = None,
) -> tuple[ConversationOut, datetime]:
    """One chat-list row plus the time used to sort the list."""
    payload = ConversationOut(
        id=conv.id,
        type=conv.type,
        other_user=ChatUserOut.model_validate(other),
        last_message=MessageOut.model_validate(last) if last else None,
        unread_count=unread or 0,
        other_last_read_at=other_last_read_at,
        other_last_delivered_at=other_last_delivered_at,
        can_send=block_reason is None,
        send_block_reason=block_reason,
    )
    return payload, last.sent_at if last else conv.created_at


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

    me = await session.get(User, me_id)
    region_map = await _region_ids_for_users(session, [me_id, other.id])
    block_reason = (
        _block_reason(me, other, region_map[me_id], region_map[other.id])
        if me
        else SEND_BLOCKED_REASON
    )

    payload, _ = _conversation_payload(
        conv,
        other,
        last,
        unread,
        other_member.last_read_at,
        other_member.last_delivered_at,
        block_reason,
    )
    return payload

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
    cached = await cache.get_conversations(me_id)
    if cached is not None:
        return cached

    now = _now()
    me_member = aliased(ConversationMember)
    other_member = aliased(ConversationMember)
    other_user = aliased(User)

    # 1. Conversations + the other participant + both receipt timestamps.
    rows = (await session.execute(
        select(
            Conversation,
            me_member.last_read_at,
            other_member.last_read_at,
            other_member.last_delivered_at,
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

    # Alignment (visibility/region match) for every row in one region query.
    me_user = await session.get(User, me_id)
    region_map = await _region_ids_for_users(
        session, {me_id, *(row[4].id for row in rows)}
    )
    built = []
    for conv, _my_read, other_read, other_delivered, other in rows:
        block_reason = (
            _block_reason(me_user, other, region_map[me_id], region_map[other.id])
            if me_user
            else SEND_BLOCKED_REASON
        )
        built.append(
            _conversation_payload(
                conv,
                other,
                last_by_conv.get(conv.id),
                unread_by_conv.get(conv.id),
                other_read,
                other_delivered,
                block_reason,
            )
        )
    built.sort(key=lambda item: item[1], reverse=True)
    payload = [conversation for conversation, _ in built]
    await cache.set_conversations(me_id, [c.model_dump(mode="json") for c in payload])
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
        await cache.invalidate_conversations([current_user.id, target.id])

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

    page = list(reversed(rows[:limit]))  # oldest first, for display
    return {
        "items": page,
        "has_more": has_more,
        "next_cursor": page[0].id if has_more and page else None,
    }


@router.post("/conversations/{conversation_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def mark_read(
    conversation_id: int,
    session: session_dependency,
    current_user=Depends(IsAuthenticated()),
):
    member = await _require_member(session, conversation_id, current_user.id)
    now = _now()
    member.last_read_at = now
    member.last_delivered_at = now  # reading a message means it arrived first
    await session.commit()

    member_ids = await _member_ids(session, conversation_id)
    await cache.invalidate_conversations(member_ids)
    # Tell the other members (and the reader's other tabs), so the sender sees
    # the blue tick without a reload.
    await manager.send_to_users(
        member_ids,
        {
            "type": "read",
            "conversation_id": conversation_id,
            "user_id": current_user.id,
            "at": now.isoformat(),
        },
    )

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
        "ticket": create_ws_ticket(current_user.id, current_user.token_version),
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
    user = await session.get(User, user_id)
    if user is None or payload.get("ver", 0) != user.token_version:
        return None  # ticket issued before a password reset
    return user


async def _send_error(websocket: WebSocket, detail: str, client_id: Optional[str] = None) -> None:
    payload = {"type": "error", "detail": detail}
    if client_id:
        payload["client_id"] = client_id
    await websocket.send_json(payload)


def _client_id(data: dict) -> Optional[str]:
    """The sender's temporary id for optimistic UI; empty means absent."""
    raw = data.get("client_id")
    if not isinstance(raw, str) or not raw.strip():
        return None
    return raw.strip()[:64]


async def _broadcast_typing(user_id: int, username: str, data: dict) -> None:
    """Tell the other members that this user is typing. Nothing is stored."""
    conversation_id = data.get("conversation_id")
    if not isinstance(conversation_id, int) or conversation_id <= 0:
        return
    async with AsyncSessionLocal() as session:
        member_ids = await _member_ids(session, conversation_id)
    if user_id not in member_ids:
        return
    await manager.send_to_users(
        [member_id for member_id in member_ids if member_id != user_id],
        {
            "type": "typing",
            "conversation_id": conversation_id,
            "user_id": user_id,
            "username": username,
        },
    )


async def _handle_message(user_id: int, data: dict, websocket: WebSocket) -> None:
    """Save one chat message, push it to members and record delivery."""
    client_id = _client_id(data)
    conversation_id = data.get("conversation_id")
    content = (data.get("content") or "").strip()[:4000]
    if not content or not isinstance(conversation_id, int) or conversation_id <= 0:
        await _send_error(websocket, "Message could not be sent", client_id)
        return

    save_started = time.perf_counter()
    try:
        async with AsyncSessionLocal() as session:
            member_ids = await _member_ids(session, conversation_id)
            if user_id not in member_ids:
                await _send_error(websocket, "You are not in this conversation", client_id)
                return

            # Check the visibility/region alignment for EVERY message before
            # saving, so a changed visibility or region blocks sending at once.
            other_ids = [mid for mid in member_ids if mid != user_id]
            if other_ids:
                me = await session.get(User, user_id)
                others = (
                    await session.scalars(select(User).where(User.id.in_(other_ids)))
                ).all()
                region_map = await _region_ids_for_users(
                    session, [user_id, *other_ids]
                )
                block_reason = None if me else SEND_BLOCKED_REASON
                if me:
                    for other in others:
                        block_reason = _block_reason(
                            me, other, region_map[user_id], region_map[other.id]
                        )
                        if block_reason:
                            break
                if block_reason:
                    await _send_error(websocket, block_reason, client_id)
                    return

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
            message_out = MessageOut.model_validate(message).model_dump(mode="json")
    except Exception:
        logger.exception(
            "ws_message_save_failed", extra={"conversation_id": conversation_id}
        )
        await _send_error(websocket, "Message could not be sent", client_id)
        return

    logger.debug(
        "ws_message_saved",
        extra={
            "conversation_id": conversation_id,
            "duration_ms": elapsed_ms(save_started),
        },
    )
    await cache.add_message(message_out)
    # A new message changes the chat list of every member.
    await cache.invalidate_conversations(member_ids)

    out = {"type": "message", "client_id": client_id, "message": message_out}
    # Send to everyone in the conversation, including the sender, so all of
    # the sender's open tabs stay in sync.
    reached = await manager.send_to_users(member_ids, out)

    # A member with an open socket has received the message now. Offline
    # members get the delivery mark when they mark it read.
    delivered_users = [member_id for member_id in reached if member_id != user_id]
    if not delivered_users:
        return
    delivered_at = _now()
    async with AsyncSessionLocal() as session:
        await session.execute(
            update(ConversationMember)
            .where(
                ConversationMember.conversation_id == conversation_id,
                ConversationMember.user_id.in_(delivered_users),
            )
            .values(last_delivered_at=delivered_at)
        )
        await session.commit()
    await cache.invalidate_conversations(member_ids)
    for member_id in delivered_users:
        await manager.send_to_users(
            member_ids,
            {
                "type": "delivered",
                "conversation_id": conversation_id,
                "user_id": member_id,
                "at": delivered_at.isoformat(),
            },
        )


@router.websocket("/ws")
async def chat_websocket(websocket: WebSocket, ticket: str = Query(...)):
    # A socket is not an HTTP request, so it gets its own trace id. Every log
    # line of this connection shares it.
    request_id_var.set(f"ws-{uuid.uuid4().hex[:16]}")
    connected_at = time.perf_counter()

    # Only same-site pages may open the socket, and only with a fresh ticket.
    origin = websocket.headers.get("origin")
    if not _origin_allowed(origin):
        logger.warning(
            "ws_rejected", extra={"reason": "forbidden_origin", "origin": origin}
        )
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
                logger.info(
                    "ws_idle_timeout", extra={"idle_seconds": WS_IDLE_TIMEOUT_SECONDS}
                )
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
                cid = _client_id(data) if isinstance(data, dict) else None
                await _send_error(websocket, "You are sending messages too fast", cid)
                continue
            frame_times.append(now_frame)

            if not isinstance(data, dict):
                continue
            frame_type = data.get("type")
            if frame_type == "typing":
                await _broadcast_typing(user_id, user.username, data)
            elif frame_type == "message":
                await _handle_message(user_id, data, websocket)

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