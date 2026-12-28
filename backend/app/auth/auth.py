import logging
from datetime import datetime, timedelta, timezone
from typing import Optional
from typing_extensions import Annotated
import jwt
from fastapi import Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordBearer, OAuth2PasswordRequestForm
from sqlalchemy.exc import IntegrityError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from fastapi import APIRouter
from app.schemas import UserOut, UserCreate, LoginResponse

from app.database import get_async_session
from app.models import User, Group
from app.rate_limit import client_ip, login_limiter, register_limiter
from app.logging_config import user_id_var

# load settings
from app.config import settings

logger = logging.getLogger(__name__)

SECRET_KEY = settings.secret_key  # Replace with your actual secret key
ALGORITHM = "HS256"
ACCESS_TOKEN_EXPIRE_MINUTES = 60 * 2 # 2 HOURS

# A WebSocket ticket is a very short-lived JWT used exactly once, so the real
# access token never has to travel in a URL (and therefore never lands in
# proxy/browser-server access logs).
WS_TICKET_EXPIRE_SECONDS = 30
WS_TICKET_SCOPE = "ws"

session_dependency = Annotated[AsyncSession, Depends(get_async_session)]

# Verified even when the email does not exist, so "unknown user" and "wrong
# password" take the same time and cannot be told apart by a stopwatch.
_DUMMY_PASSWORD_HASH = User.hash_password("timing-equaliser-not-a-real-password")


oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/auth/login")

def create_access_token(data: dict, expires_delta: Optional[timedelta] = None):
    to_encode = data.copy()
    if expires_delta:
        expire = datetime.now(timezone.utc) + expires_delta
    else:
        expire = datetime.now(timezone.utc) + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES) # it says give only 15

    to_encode.update({"exp": expire})
    return jwt.encode(to_encode, SECRET_KEY, algorithm=ALGORITHM)


def create_ws_ticket(user_id: int) -> str:
    """Short-lived, single-purpose token for the chat WebSocket."""
    return jwt.encode(
        {
            "sub": str(user_id),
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


# NOTE: the only get_current_user lives in app/auth/dependencies.py. It used to
# be duplicated here with its own session, which made it easy to import the
# wrong one.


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

    # checking email exists
    user_details = select(User).where(User.email == user_create.email)
    if await session.scalar(user_details):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email already registered")

    # checking username exists
    user_details = select(User).where(User.username == user_create.username)
    if await session.scalar(user_details):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Username already taken")

    db_user = User(
        email = user_create.email,
        username = user_create.username,
        password = User.hash_password(user_create.password)
    )

    session.add(db_user)
    try:
        await session.commit()
    except IntegrityError:
        await session.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Email or Username already exists")
    await session.refresh(db_user)
    logger.info("auth_registered", extra={"user_id": db_user.id})
    return db_user

# @router.get("/users", response_model=List[UserOut])
# async def get_users(session: session_dependency, skip: int = 0, limit: int = 30):
#     result = await session.scalars(select(User).offset(skip).limit(limit))
#     users = result.all()
#     return [UserOut.model_validate(user) for user in users]

# @router.get("/{user_id}", response_model=UserOut)
# async def get_user(user_id: int, session: session_dependency):
#     user = await session.scalar(select(User).where(User.id == user_id))
#     if not user:
#         raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
#     return user

@router.post("/login", response_model=LoginResponse)
async def login_user(
    form_data: Annotated[OAuth2PasswordRequestForm, Depends()],
    request: Request,
    session: session_dependency
):
    """ 
    Login with email and password
    Retures a JWT token to use in the Authorization header.
    """
    limit_key = f"login:{client_ip(request)}:{form_data.username.lower()}"
    retry_after = login_limiter.hit(limit_key)
    if retry_after:
        logger.warning("auth_rate_limited", extra={"action": "login", "retry_after_s": retry_after})
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Too many login attempts. Please try again later.",
            headers={"Retry-After": str(retry_after)},
        )

    # user_details = select(User).where(User.email == form_data.username) # here username is email
    user_details = (
        select(User)
        .options(selectinload(User.groups).selectinload(Group.permissions))
        .where(User.email == form_data.username)  # here username is email
    )
    user = await session.scalar(user_details)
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
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    groups = [g.name for g in user.groups]
    permissions = sorted({perm.codename for g in user.groups for perm in g.permissions})
    access_token = create_access_token(
        data={
            "sub": str(user.id),
            "groups": groups,
            "permissions": permissions
            }, 
        expires_delta=access_token_expires,
    )
    return {
        "access_token": access_token,
        "token_type": "bearer",
        "user_id": user.id,
        "username": user.username,
        "groups": groups,
        "permissions": permissions,
        "is_superuser": user.is_superuser
    }
