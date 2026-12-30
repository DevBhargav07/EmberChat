"""User administration: profile, listing, groups, permissions and status."""

import re

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from typing_extensions import Annotated

from app.auth.permissions import IsAuthenticated, IsSuperuser, require_permission_
from app.database import get_async_session
from app.models import Group, Permission, User
from app.schemas import (
    CreateGroup,
    CreatePermission,
    GroupDetailOut,
    GroupOut,
    PermissionOut,
    ProfileResponse,
    UpdateActiveStatus,
    UpdateSuperuserStatus,
    UpdateUserBasic,
    UpdateUserGroups,
    UserDetailOut,
    UserListOut,
    UserOut,
)

router = APIRouter(prefix="/users", tags=["users"])

session_dependency = Annotated[AsyncSession, Depends(get_async_session)]

EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def _user_detail(user: User) -> dict:
    """Response shape shared by the user-detail endpoints. Needs user.groups loaded."""
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "created_at": user.created_at,
        "is_active": user.is_active,
        "is_superuser": user.is_superuser,
        "groups": [g.name for g in user.groups],
    }


async def _get_user_or_404(session: AsyncSession, user_id: int) -> User:
    """Load a user with their groups, or raise 404."""
    user = await session.scalar(
        select(User).options(selectinload(User.groups)).where(User.id == user_id)
    )
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user


def _group_detail(group: Group) -> dict:
    return {"id": group.id, "name": group.name, "permissions": [p.codename for p in group.permissions]}


# ------------------------------- Profile -------------------------------


@router.get("/me", response_model=ProfileResponse)
async def get_my_profile(
    session: session_dependency,
    current_user: User = Depends(IsAuthenticated()),
):
    stmt = (
        select(User)
        .options(
            selectinload(User.groups).selectinload(Group.permissions),
            selectinload(User.permissions),  # direct grants, not only group ones
        )
        .where(User.id == current_user.id)
        .execution_options(populate_existing=True)
    )
    user = await session.scalar(stmt)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    permissions = sorted(
        {p.codename for g in user.groups for p in g.permissions}
        | {p.codename for p in user.permissions}
    )
    return {
        "id": user.id,
        "username": user.username,
        "email": user.email,
        "created_at": user.created_at,
        "is_superuser": user.is_superuser,
        "groups": [g.name for g in user.groups],
        "permissions": permissions,
    }


@router.get("/", response_model=list[UserListOut])
async def get_users(
    session: session_dependency,
    # The page is gated on view_users in the UI; enforce it here too so any
    # authenticated account cannot list every user's email address.
    _: User = Depends(require_permission_("view_users")),
):
    users = (
        await session.scalars(
            select(User)
            .options(
                selectinload(User.groups).selectinload(Group.permissions),
                selectinload(User.permissions),
            )
            .order_by(User.id)
            .limit(100)
        )
    ).all()
    return [
        {
            "id": user.id,
            "email": user.email,
            "username": user.username,
            "created_at": user.created_at,
            "is_superuser": user.is_superuser,
            "groups": [g.name for g in user.groups],
            "permissions": sorted(
                {p.codename for g in user.groups for p in g.permissions}
                | {p.codename for p in user.permissions}
            ),
        }
        for user in users
    ]


# -------------------------------- Groups --------------------------------


@router.get("/groups", response_model=list[GroupOut])
async def list_groups(
    session: session_dependency,
    _=Depends(require_permission_("change_users")),
):
    result = await session.scalars(select(Group))
    return result.all()


@router.get("/admin/groups", response_model=list[GroupDetailOut])
async def list_groups_detailed(
    session: session_dependency,
    _=Depends(require_permission_("change_groups")),
):
    groups = (
        await session.scalars(select(Group).options(selectinload(Group.permissions)))
    ).all()
    return [
        {"id": g.id, "name": g.name, "permissions": [p.codename for p in g.permissions]}
        for g in groups
    ]


@router.post("/admin/groups", response_model=GroupDetailOut, status_code=status.HTTP_201_CREATED)
async def create_group(
    payload: CreateGroup,
    session: session_dependency,
    _=Depends(require_permission_("add_groups")),
):
    existing = await session.scalar(select(Group).where(Group.name == payload.name))
    if existing:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Group already exists")

    group = Group(name=payload.name)
    if payload.permission_ids:
        perms = (
            await session.scalars(
                select(Permission).where(Permission.id.in_(payload.permission_ids))
            )
        ).all()
        group.permissions = list(perms)

    session.add(group)
    await session.commit()
    await session.refresh(group, attribute_names=["permissions"])
    return _group_detail(group)


@router.delete("/admin/groups/{group_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_group(
    group_id: int,
    session: session_dependency,
    _=Depends(require_permission_("delete_groups")),
):
    group = await session.get(Group, group_id)
    if not group:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Group not found")
    await session.delete(group)
    await session.commit()


# ------------------------------ Permissions ------------------------------


@router.get("/admin/permissions", response_model=list[PermissionOut])
async def list_permissions(
    session: session_dependency,
    _=Depends(require_permission_("view_permissions")),
):
    result = await session.scalars(select(Permission))
    return result.all()


@router.post("/admin/permissions", response_model=PermissionOut, status_code=status.HTTP_201_CREATED)
async def create_permission(
    payload: CreatePermission,
    session: session_dependency,
    _=Depends(require_permission_("add_permissions")),
):
    existing = await session.scalar(
        select(Permission).where(Permission.codename == payload.codename)
    )
    if existing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Permission codename already exists"
        )

    permission = Permission(**payload.model_dump())
    session.add(permission)
    await session.commit()
    await session.refresh(permission)
    return permission


# ------------------------------ Users by id ------------------------------


@router.get("/{user_id}", response_model=UserDetailOut)
async def get_user_detail(
    user_id: int,
    session: session_dependency,
    _=Depends(require_permission_("change_users")),
):
    return _user_detail(await _get_user_or_404(session, user_id))


@router.put("/{user_id}/groups", response_model=UserOut)
async def update_user_groups(
    user_id: int,
    payload: UpdateUserGroups,
    session: session_dependency,
    _=Depends(require_permission_("change_users")),
):
    user = await _get_user_or_404(session, user_id)
    new_groups = (
        await session.scalars(select(Group).where(Group.id.in_(payload.group_ids)))
    ).all()
    user.groups = list(new_groups)
    await session.commit()
    await session.refresh(user)
    return user


@router.put("/{user_id}", response_model=UserDetailOut)
async def update_user_basic(
    user_id: int,
    payload: UpdateUserBasic,
    session: session_dependency,
    _=Depends(require_permission_("change_users")),
):
    user = await _get_user_or_404(session, user_id)

    username = payload.username.strip()
    email = payload.email.strip()
    if not username:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Username cannot be empty")
    if not EMAIL_PATTERN.match(email):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid email address")

    duplicate = await session.scalar(
        select(User).where(User.id != user_id, (User.username == username) | (User.email == email))
    )
    if duplicate:
        if duplicate.username == username:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Username already taken")
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email already in use")

    user.username = username
    user.email = email
    await session.commit()
    # expire_on_commit is off, so user.groups is still loaded: no second query.
    return _user_detail(user)


@router.put("/{user_id}/active", response_model=UserDetailOut)
async def update_user_active_status(
    user_id: int,
    payload: UpdateActiveStatus,
    session: session_dependency,
    current_user: User = Depends(IsSuperuser()),
):
    user = await _get_user_or_404(session, user_id)
    if user.id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot deactivate your own account",
        )
    user.is_active = payload.is_active
    await session.commit()
    return _user_detail(user)


@router.put("/{user_id}/superuser", response_model=UserDetailOut)
async def update_user_superuser_status(
    user_id: int,
    payload: UpdateSuperuserStatus,
    session: session_dependency,
    current_user: User = Depends(IsSuperuser()),
):
    user = await _get_user_or_404(session, user_id)
    if user.id == current_user.id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="You cannot change your own superuser status",
        )
    user.is_superuser = payload.is_superuser
    await session.commit()
    return _user_detail(user)
