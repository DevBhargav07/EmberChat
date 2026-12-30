"""Permission checks and the default permission/group seeding for startup.

A permission is checked in three ways:
- the user is a superuser: always allowed;
- a direct grant in user_permissions;
- a grant through a group in group_permissions.
"""

from typing import Type

from fastapi import Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dependencies import CurrentUser, SessionDep, get_current_user
from app.database import Base
from app.models import Group, GroupPermission, Permission, User, UserGroup, UserPermission


class BasePermission:
    """Base class for reusable permission dependencies, like DRF's."""

    message = "You do not have permission to perform this action."

    def has_permission(self, user: User) -> bool:
        raise NotImplementedError

    def __call__(self, user: User = Depends(get_current_user)) -> User:
        if not self.has_permission(user):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=self.message)
        return user


class IsAuthenticated(BasePermission):
    message = "Authentication required."

    def has_permission(self, user: User) -> bool:
        return user is not None


class IsSuperuser(BasePermission):
    message = "Superuser privileges are required."

    def has_permission(self, user: User) -> bool:
        return user.is_superuser


class IsActive(BasePermission):
    message = "Account is inactive."

    def has_permission(self, user: User) -> bool:
        return user.is_active


def require_permissions(*permission_classes: Type[BasePermission]):
    def dependency(user: User = Depends(get_current_user)) -> User:
        for perm_cls in permission_classes:
            perm = perm_cls()
            if not perm.has_permission(user):
                raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=perm.message)
        return user

    return dependency


async def check_permission(user: User, codename: str, session: AsyncSession) -> bool:
    """Return True when the user has the permission directly or via a group."""
    if user.is_superuser:
        return True

    direct_grant = (
        select(Permission.id)
        .join(UserPermission, UserPermission.permission_id == Permission.id)
        .where(UserPermission.user_id == user.id, Permission.codename == codename)
    )
    if await session.scalar(direct_grant):
        return True

    group_grant = (
        select(Permission.id)
        .join(GroupPermission, GroupPermission.permission_id == Permission.id)
        .join(UserGroup, UserGroup.group_id == GroupPermission.group_id)
        .where(UserGroup.user_id == user.id, Permission.codename == codename)
    )
    return await session.scalar(group_grant) is not None


def require_permission_(codename: str):
    """Dependency factory: ``Depends(require_permission_("view_users"))``."""

    async def checker(current_user: CurrentUser, session: SessionDep):
        if not await check_permission(current_user, codename, session):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Permission Denied: {codename}",
            )
        return current_user

    return checker


# ---------------------- Auto-generating CRUD permissions ----------------------


async def ensure_crud_permissions(session: AsyncSession) -> None:
    """Create one view/add/change/delete permission for every model.

    Idempotent: safe to run on every startup.
    """
    system_tables = {"user_groups", "group_permissions", "user_permissions"}
    models = [
        mapper.class_
        for mapper in Base.registry.mappers
        if mapper.class_.__tablename__ not in system_tables
    ]

    for model in models:
        table_name = model.__tablename__
        for action in ("view", "add", "change", "delete"):
            codename = f"{action}_{table_name}"
            exists = await session.scalar(select(Permission).where(Permission.codename == codename))
            if not exists:
                session.add(
                    Permission(
                        model_name=table_name,
                        codename=codename,
                        name=f"Can {action} {table_name}",
                    )
                )

    # Permissions the code checks explicitly but that are not CRUD on a model.
    # Without this row, start_chat could never be granted to a normal account.
    for codename, model_name, name in (("start_chat", "chat", "Can start new conversations"),):
        exists = await session.scalar(select(Permission).where(Permission.codename == codename))
        if not exists:
            session.add(Permission(model_name=model_name, codename=codename, name=name))

    await session.commit()  # commit once, outside the loops


# ---------------------------- Default groups ----------------------------


async def _get_or_create_group(session: AsyncSession, name: str) -> Group:
    group = await session.scalar(select(Group).where(Group.name == name))
    if group is None:
        group = Group(name=name)
        session.add(group)
        await session.flush()
    return group


async def _grant_missing_permissions(
    session: AsyncSession, group: Group, permissions: list[Permission]
) -> None:
    """Add only the grants the group does not have yet (one query, not N)."""
    existing = set(
        await session.scalars(
            select(GroupPermission.permission_id).where(GroupPermission.group_id == group.id)
        )
    )
    for perm in permissions:
        if perm.id not in existing:
            session.add(GroupPermission(group_id=group.id, permission_id=perm.id))


# Real-world role groups. Each entry maps a group name to either "all"
# permissions, "no_delete" (manage without deleting), or an explicit set of
# permission codenames.
DEFAULT_GROUPS: dict[str, str | set[str]] = {
    "Admin": "all",
    "Manager": "no_delete",
    "Moderator": {
        "view_users",
        "change_users",
        "view_groups",
        "view_conversations",
        "view_messages",
        "delete_messages",
        "start_chat",
    },
    "Support": {
        "view_users",
        "change_users",
        "view_conversations",
        "view_messages",
        "start_chat",
    },
    "Member": {
        "view_users",
        "view_regions",
        "view_conversations",
        "view_messages",
        "start_chat",
    },
    "Guest": {
        "view_conversations",
        "view_messages",
        "start_chat",
    },
}


def _group_permissions(name: str, all_permissions: list[Permission]) -> list[Permission]:
    rule = DEFAULT_GROUPS[name]
    if rule == "all":
        return all_permissions
    if rule == "no_delete":
        return [p for p in all_permissions if not p.codename.startswith("delete_")]
    return [p for p in all_permissions if p.codename in rule]


async def ensure_default_groups(session: AsyncSession) -> None:
    """Create the default role groups and seed their permissions.

    Admin gets every permission. Manager gets all except delete_*. Moderator,
    Support, Member and Guest get a fixed set of permissions. Idempotent:
    safe to run on every startup.
    """
    all_permissions = list(await session.scalars(select(Permission)))

    admin_group = await _get_or_create_group(session, "Admin")
    for name in DEFAULT_GROUPS:
        group = await _get_or_create_group(session, name)
        await _grant_missing_permissions(
            session, group, _group_permissions(name, all_permissions)
        )

    await session.commit()

    first_superuser = await session.scalar(
        select(User).where(User.is_superuser.is_(True)).order_by(User.id.asc())
    )
    if first_superuser:
        in_admin = await session.scalar(
            select(UserGroup).where(
                UserGroup.user_id == first_superuser.id,
                UserGroup.group_id == admin_group.id,
            )
        )
        if not in_admin:
            session.add(UserGroup(user_id=first_superuser.id, group_id=admin_group.id))
            await session.commit()
