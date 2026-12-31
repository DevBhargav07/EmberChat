"""Resolve the signed-in user from the Bearer token.

This is the only get_current_user in the codebase. Every route, permission
class and permission check depends on it, either directly or through
``IsAuthenticated`` / ``require_permission_``.
"""

from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from typing_extensions import Annotated

from app.auth.auth import decode_access_token
from app.database import get_async_session
from app.logging_config import user_id_var
from app.models import User

# tokenUrl points Swagger UI's Authorize button at the real login route.
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")

SessionDep = Annotated[AsyncSession, Depends(get_async_session)]


async def get_current_user(session: SessionDep, token: str = Depends(oauth2_scheme)) -> User:
    try:
        payload = decode_access_token(token)
        user_id = int(payload.get("sub"))
    except (ValueError, TypeError):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication credentials",
            headers={"WWW-Authenticate": "Bearer"},
        ) from None

    user = await session.scalar(select(User).where(User.id == user_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User not found")
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="User account is inactive")
    if payload.get("ver", 0) != user.token_version:
        # The password was reset after this token was issued.
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session expired. Please log in again.",
            headers={"WWW-Authenticate": "Bearer"},
        )

    # Every log line of this request now carries the user id.
    user_id_var.set(user.id)
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
