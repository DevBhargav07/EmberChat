"""Health, region list, region requests and profile visibility endpoints."""

import logging
from datetime import datetime, timezone
from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload
from typing_extensions import Annotated

from app import cache
from app.auth.permissions import IsAuthenticated, IsSuperuser
from app.chat_manager import manager
from app.database import get_async_session
from app.models import ConversationMember, Region, RegionRequest, User, VisibilityLevel
from app.schemas import (
    HealthResponse,
    MyVisibilityOut,
    RegionCreate,
    RegionOut,
    RegionRequestCreate,
    RegionRequestOut,
    RegionRequestReview,
    VisibilityUpdate,
)

router = APIRouter(prefix="/chat", tags=["chat"])

session_dependency = Annotated[AsyncSession, Depends(get_async_session)]

logger = logging.getLogger(__name__)


@router.api_route("/health", methods=["GET", "HEAD"], response_model=HealthResponse)
async def health_check():
    return {"response": "ok"}


@router.get("/regions", response_model=List[RegionOut])
async def list_regions(
    session: session_dependency,
    _: User = Depends(IsAuthenticated()),
):
    result = await session.scalars(select(Region).order_by(Region.name))
    return result.all()


def _clean_region_name(value: str) -> str:
    name = value.strip()
    if len(name) < 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Region name must be at least 2 characters",
        )
    return name


@router.post("/regions", response_model=RegionOut, status_code=status.HTTP_201_CREATED)
async def create_region(
    payload: RegionCreate,
    session: session_dependency,
    _: User = Depends(IsSuperuser()),
):
    """Create a new region. Only a superuser can do this."""
    name = _clean_region_name(payload.name)
    existing = await session.scalar(
        select(Region).where(func.lower(Region.name) == name.lower())
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Region already exists",
        )

    region = Region(name=name)
    session.add(region)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Region already exists",
        ) from None
    await session.refresh(region)
    return region


def _region_request_out(
    request: RegionRequest,
    requested_by_username: str,
    reviewed_by_username: str | None,
) -> dict:
    return {
        "id": request.id,
        "name": request.name,
        "reason": request.reason,
        "status": request.status,
        "requested_by_id": request.requested_by_id,
        "requested_by_username": requested_by_username,
        "region_id": request.region_id,
        "reviewed_by_id": request.reviewed_by_id,
        "reviewed_by_username": reviewed_by_username,
        "review_note": request.review_note,
        "created_at": request.created_at,
        "reviewed_at": request.reviewed_at,
    }


async def _region_request_rows(
    session: AsyncSession,
    *,
    request_id: int | None = None,
    requested_by_id: int | None = None,
):
    requester = aliased(User)
    reviewer = aliased(User)
    stmt = (
        select(RegionRequest, requester.username, reviewer.username)
        .join(requester, RegionRequest.requested_by_id == requester.id)
        .outerjoin(reviewer, RegionRequest.reviewed_by_id == reviewer.id)
    )
    if request_id is not None:
        stmt = stmt.where(RegionRequest.id == request_id)
    if requested_by_id is not None:
        stmt = stmt.where(RegionRequest.requested_by_id == requested_by_id)
    stmt = stmt.order_by(RegionRequest.created_at.desc(), RegionRequest.id.desc())
    return (await session.execute(stmt)).all()


@router.get("/region-requests", response_model=List[RegionRequestOut])
async def list_region_requests(
    session: session_dependency,
    current_user: User = Depends(IsAuthenticated()),
):
    """A superuser sees every request. Other users see only their own."""
    rows = await _region_request_rows(
        session,
        requested_by_id=None if current_user.is_superuser else current_user.id,
    )
    return [_region_request_out(req, requester, reviewer) for req, requester, reviewer in rows]


@router.post(
    "/region-requests",
    response_model=RegionRequestOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_region_request(
    payload: RegionRequestCreate,
    session: session_dependency,
    current_user: User = Depends(IsAuthenticated()),
):
    """Ask a superuser to create a region that does not exist yet."""
    name = _clean_region_name(payload.name)
    existing = await session.scalar(
        select(Region).where(func.lower(Region.name) == name.lower())
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Region already exists",
        )
    duplicate = await session.scalar(
        select(RegionRequest).where(
            func.lower(RegionRequest.name) == name.lower(),
            RegionRequest.status == "pending",
        )
    )
    if duplicate:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="A request for this region is already pending",
        )

    request = RegionRequest(
        name=name,
        reason=(payload.reason or "").strip() or None,
        requested_by_id=current_user.id,
        status="pending",
    )
    session.add(request)
    await session.commit()
    await session.refresh(request)
    return _region_request_out(request, current_user.username, None)


@router.post("/region-requests/{request_id}/approve", response_model=RegionRequestOut)
async def approve_region_request(
    request_id: int,
    session: session_dependency,
    current_user: User = Depends(IsSuperuser()),
):
    """Superuser creates the region and marks the request approved."""
    request = await session.get(RegionRequest, request_id)
    if request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Region request not found")
    if request.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Region request has already been reviewed",
        )

    existing = await session.scalar(
        select(Region).where(func.lower(Region.name) == request.name.lower())
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Region already exists",
        )

    region = Region(name=request.name)
    session.add(region)
    await session.flush()
    request.status = "approved"
    request.region_id = region.id
    request.reviewed_by_id = current_user.id
    request.reviewed_at = datetime.now(timezone.utc)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Region already exists",
        ) from None

    rows = await _region_request_rows(session, request_id=request_id)
    req, requester, reviewer = rows[0]
    return _region_request_out(req, requester, reviewer)


@router.post("/region-requests/{request_id}/reject", response_model=RegionRequestOut)
async def reject_region_request(
    request_id: int,
    session: session_dependency,
    current_user: User = Depends(IsSuperuser()),
    payload: RegionRequestReview | None = None,
):
    """Superuser rejects the request. No region is created."""
    request = await session.get(RegionRequest, request_id)
    if request is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Region request not found")
    if request.status != "pending":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Region request has already been reviewed",
        )

    request.status = "rejected"
    request.reviewed_by_id = current_user.id
    request.reviewed_at = datetime.now(timezone.utc)
    request.review_note = (payload.note.strip() if payload and payload.note else None) or None
    await session.commit()

    rows = await _region_request_rows(session, request_id=request_id)
    req, requester, reviewer = rows[0]
    return _region_request_out(req, requester, reviewer)


@router.get("/me/visibility", response_model=MyVisibilityOut)
async def get_my_visibility(
    session: session_dependency,
    current_user: User = Depends(IsAuthenticated()),
):
    stmt = (
        select(User)
        .options(selectinload(User.regions))
        .where(User.id == current_user.id)
    )
    user = await session.scalar(stmt)
    return {
        "visibility": user.visibility.value,
        "regions": user.regions,
    }


@router.put("/me/visibility", response_model=MyVisibilityOut)
async def update_my_visibility(
    payload: VisibilityUpdate,
    session: session_dependency,
    current_user: User = Depends(IsAuthenticated()),
):
    if payload.visibility not in {v.value for v in VisibilityLevel}:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid visibility value",
        )

    regions = []
    if payload.visibility == "region":
        region_ids = set(payload.region_ids or [])
        if not region_ids:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Select at least one region",
            )
        regions = list(
            await session.scalars(select(Region).where(Region.id.in_(region_ids)))
        )
        if len(regions) != len(region_ids):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="One or more regions do not exist",
            )

    user = await session.scalar(
        select(User)
        .options(selectinload(User.regions))
        .where(User.id == current_user.id)
        # Reload even if the auth dependency already loaded this user.
        .execution_options(populate_existing=True)
    )
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    user.visibility = VisibilityLevel(payload.visibility)
    user.regions = regions

    try:
        await session.commit()
    except Exception:
        await session.rollback()
        logger.exception("update_my_visibility failed for user %s", current_user.id)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Could not update visibility",
        ) from None

    await session.refresh(user, attribute_names=["visibility", "regions"])

    # The chat list stores can_send, so clear the cache of this user and of
    # every user who shares a conversation with them.
    conv_ids = (
        await session.scalars(
            select(ConversationMember.conversation_id).where(
                ConversationMember.user_id == user.id
            )
        )
    ).all()
    affected_users = {user.id}
    if conv_ids:
        partner_ids = (
            await session.scalars(
                select(ConversationMember.user_id).where(
                    ConversationMember.conversation_id.in_(conv_ids)
                )
            )
        ).all()
        affected_users.update(partner_ids)
    await cache.invalidate_conversations(affected_users)

    # Tell every affected open chat right away, so the send button and the
    # match notice update without waiting for the next refresh.
    await manager.send_to_users(
        affected_users,
        {"type": "visibility_changed", "user_id": user.id},
    )

    return {"visibility": user.visibility.value, "regions": user.regions}

