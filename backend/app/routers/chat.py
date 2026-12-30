"""Health, region list and profile visibility endpoints."""

import logging
from typing import List

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from typing_extensions import Annotated

from app import cache
from app.auth.permissions import IsAuthenticated
from app.chat_manager import manager
from app.database import get_async_session
from app.models import ConversationMember, Region, User, VisibilityLevel
from app.schemas import HealthResponse, MyVisibilityOut, RegionOut, VisibilityUpdate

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

