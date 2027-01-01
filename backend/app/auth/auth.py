import hashlib
import logging
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from typing_extensions import Annotated

from app.config import settings
from app.database import get_async_session
from app.logging_config import user_id_var
from app.models import Group, PasswordResetToken, User
from app.rate_limit import (
    client_ip,
    login_limiter,
    password_reset_confirm_limiter,
    password_reset_limiter,
    register_limiter,
)
from app.schemas import (
    LoginResponse,
    PasswordResetConfirm,
    PasswordResetDoneOut,
    PasswordResetRequest,
    PasswordResetRequestOut,
    PasswordResetValidateOut,
    UserCreate,
    UserOut,
)
from app.services import mail

logger = logging.getLogger(__name__)

SECRET_KEY = settings.secret_key
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 2  # 2 hours

# A WebSocket ticket is a very short-lived JWT used exactly once, so the real
# access token never has to travel in a URL (and therefore never lands in
# proxy/browser-server access logs).
WS_TICKET_EXPIRE_SECONDS = 30
WS_TICKET_SCOPE = "ws"

session_dependency = Annotated[AsyncSession, Depends(get_async_session)]

# Verified even when the email does not exist, so "unknown user" and "wrong
# password" take the same time and cannot be told apart by a stopwatch.
_DUMMY_PASSWORD_HASH = User.hash_password("timing-equaliser-not-a-real-password")


def create_access_token(data: dict, expires_delta: Optional[timedelta] = None) -> str:
    expires_delta = expires_delta or timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    to_encode = {**data, "exp": datetime.now(timezone.utc) + expires_delta}
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def create_ws_ticket(user_id: int, token_version: int = 0) -> str:
    """Short-lived, single-purpose token for the chat WebSocket."""
    return jwt.encode(
        {
            "sub": str(user_id),
            "ver": token_version,
            "scope": WS_TICKET_SCOPE,
            "exp": datetime.now(timezone.utc) + timedelta(seconds=WS_TICKET_EXPIRE_SECONDS),
        },
        SECRET_KEY,
        algorithm=ALGORITHM,
    )


def decode_access_token(token: str) -> dict:
    try:
        return jwt.decode(token, SECRET_KEY, algorithms=[ALGORITHM])
    except jwt.InvalidTokenError:
        raise ValueError("Invalid or expired token")


def _hash_reset_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _as_utc(value: datetime) -> datetime:
    """SQLite drops the timezone, so treat stored naive times as UTC."""
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


async def _get_valid_reset_token(session: AsyncSession, token: str) -> Optional[PasswordResetToken]:
    reset = await session.scalar(
        select(PasswordResetToken).where(
            PasswordResetToken.token_hash == _hash_reset_token(token)
        )
    )
    if reset is None or reset.used_at is not None:
        return None
    if _as_utc(reset.expires_at) <= datetime.now(timezone.utc):
        return None
    return reset


# NOTE: the only get_current_user lives in app/auth/dependencies.py.

router = APIRouter(
    prefix="/auth",
    tags=["auth"],
)


@router.post("/register", response_model=UserOut, status_code=status.HTTP_201_CREATED)
async def create_user(user_create: UserCreate, request: Request, session: session_dependency):
    retry_after = register_limiter.hit(f"register:{client_ip(request)}")
    if retry_after:
        logger.warning("auth_rate_limited", extra={"action": "register", "retry_after_s": retry_after})
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many sign-up attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    # Store emails in lowercase so a login with different capital letters
    # (phone keyboards often capitalise the first letter) still works.
    email = user_create.email.strip().lower()
    username = user_create.username.strip()

    # Check both unique columns first so the error names the field. The
    # IntegrityError catch below still covers two sign-ups racing each other.
    if await session.scalar(select(User).where(func.lower(User.email) == email)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered")
    if await session.scalar(select(User).where(User.username == username)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Username already taken")

    db_user = User(
        email=email,
        username=username,
        password=User.hash_password(user_create.password),
    )
    session.add(db_user)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="Email or Username already exists"
        ) from None
    await session.refresh(db_user)
    logger.info("auth_registered", extra={"user_id": db_user.id})
    return db_user


@router.post("/login", response_model=LoginResponse)
async def login_user(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    request: Request,
    session: session_dependency
):
    """Log in with email and password. Returns a JWT for the Authorization header."""
    # Trim spaces and ignore email letter case, like the reset endpoint does.
    email = form_data.username.strip().lower()
    limit_key = f"login:{client_ip(request)}:{email}"
    retry_after = login_limiter.hit(limit_key)
    if retry_after:
        logger.warning("auth_rate_limited", extra={"action": "login", "retry_after_s": retry_after})
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    # The OAuth2 form calls the field "username"; this app uses the email here.
    stmt = (
        select(User)
        .options(selectinload(User.groups).selectinload(Group.permissions))
        .where(func.lower(User.email) == email)
    )
    user = await session.scalar(stmt)
    # Always run the password hash, with a dummy hash for unknown emails.
    password_ok = (user or User(password=_DUMMY_PASSWORD_HASH)).verify_password(
        form_data.password
    )
    if not user or not password_ok:
        logger.warning("auth_login_failed", extra={"reason": "invalid_credentials"})
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.is_active:
        logger.warning("auth_login_failed", extra={"reason": "inactive_account", "user_id": user.id})
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="User account is inactive")

    login_limiter.reset(limit_key)  # successful password = start with a clean slate
    user_id_var.set(user.id)
    logger.info("auth_login_succeeded")
    groups = [g.name for g in user.groups]
    permissions = sorted({perm.codename for g in user.groups for perm in g.permissions})
    access_token = create_access_token(
        data={
            "sub": str(user.id),
            "ver": user.token_version,
            "groups": groups,
            "permissions": permissions,
        },
    )
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "user_id": user.id,
        "username": user.username,
        "groups": groups,
        "permissions": permissions,
        "is_superuser": user.is_superuser,
    }


# ----------------------------- Password reset -----------------------------


@router.post("/password-reset/request", response_model=PasswordResetRequestOut)
async def request_password_reset(
    payload: PasswordResetRequest,
    request: Request,
    background_tasks: BackgroundTasks,
    session: session_dependency,
):
    """Validate the email and send a link that lets the user set a new password."""
    limit_key = f"password-reset:{client_ip(request)}:{payload.email.lower()}"
    retry_after = password_reset_limiter.hit(limit_key)
    if retry_after:
        logger.warning(
            "auth_rate_limited",
            extra={"action": "password_reset", "retry_after_s": retry_after},
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many password reset requests. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    # Step 1: validate the email against an existing account.
    user = await session.scalar(
        select(User).where(func.lower(User.email) == payload.email.lower())
    )
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="No account found with this email address",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is inactive",
        )

    # Refuse before writing a token when no delivery path exists.
    mail_configured = mail.is_mail_configured()
    if not mail_configured and not settings.expose_password_reset_link:
        logger.error("password_reset_mail_unconfigured", extra={"user_id": user.id})
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Email delivery is not configured. Please contact an administrator.",
        )

    # One active link per user. A new request replaces the previous link.
    now = datetime.now(timezone.utc)
    await session.execute(
        delete(PasswordResetToken).where(PasswordResetToken.user_id == user.id)
    )
    token = secrets.token_urlsafe(32)
    session.add(
        PasswordResetToken(
            user_id=user.id,
            token_hash=_hash_reset_token(token),
            expires_at=now + timedelta(minutes=settings.password_reset_expire_minutes),
        )
    )
    await session.commit()

    reset_link = f"{settings.frontend_url.rstrip('/')}/reset-password?token={token}"
    # The SMTP call runs after the response, in a worker thread, so a slow
    # mail server never holds up this request or other requests.
    if mail_configured:
        background_tasks.add_task(
            mail.send_password_reset_link_in_background, user.email, reset_link
        )

    logger.info(
        "auth_password_reset_requested",
        extra={"user_id": user.id, "mail_queued": mail_configured},
    )
    return {
        "message": "Password reset link sent to your email."
        if mail_configured
        else "Password reset link ready. Open the link to set a new password.",
        # Never expose the link when a real email was sent. This fallback is
        # only for local development without SMTP.
        "reset_link": reset_link if not mail_configured else None,
    }


@router.get("/password-reset/validate", response_model=PasswordResetValidateOut)
async def validate_password_reset(
    token: str,
    session: session_dependency,
):
    """Let the reset page check a link before the user types a password."""
    reset = await _get_valid_reset_token(session, token)
    if reset is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired reset link",
        )
    return {"valid": True}


@router.post("/password-reset/confirm", response_model=PasswordResetDoneOut)
async def confirm_password_reset(
    payload: PasswordResetConfirm,
    request: Request,
    session: session_dependency,
):
    """Set the new password and mark every reset token of the user as used."""
    retry_after = password_reset_confirm_limiter.hit(f"password-reset-confirm:{client_ip(request)}")
    if retry_after:
        logger.warning(
            "auth_rate_limited",
            extra={"action": "password_reset_confirm", "retry_after_s": retry_after},
        )
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many reset attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    reset = await _get_valid_reset_token(session, payload.token)
    if reset is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired reset link",
        )

    user = await session.get(User, reset.user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or expired reset link",
        )

    now = datetime.now(timezone.utc)
    user.password = User.hash_password(payload.new_password)
    # Invalidate every session issued before this reset.
    user.token_version = (user.token_version or 0) + 1
    await session.execute(
        update(PasswordResetToken)
        .where(
            PasswordResetToken.user_id == user.id,
            PasswordResetToken.used_at.is_(None),
        )
        .values(used_at=now)
    )
    await session.commit()

    logger.info("auth_password_reset_completed", extra={"user_id": user.id})
    return {"message": "Password reset successfully. You can now log in."}
