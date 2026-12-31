import hashlib
import enum

from sqlalchemy import Enum as SAEnum, Index
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy import String, ForeignKey, DateTime, func, Text
from datetime import datetime
from typing import List, Optional
from app.database import Base
from passlib.context import CryptContext


pwd_context = CryptContext(schemes=["argon2"], deprecated="auto")


#--------------------------------- Visibility level --------------------------------------------
class VisibilityLevel(str, enum.Enum):
    everyone = "everyone"
    region = "region"
    nobody = "nobody"

#--------------------------------- Region Table ----------------------------------------------

class Region(Base):
    __tablename__ = "regions"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, index=True)

    users: Mapped[List["User"]] = relationship(
        secondary="user_regions", back_populates="regions"
    )

#---------------------------------- User Region Table ---------------------------------------
class UserRegion(Base):
    __tablename__ = "user_regions"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    region_id: Mapped[int] = mapped_column(ForeignKey("regions.id"), primary_key=True)

    __table_args__ = (
        # The primary key starts with user_id, so lookups by region_id (the
        # visibility filter and region delete) need their own index.
        Index("ix_user_regions_region_id", "region_id"),
    )

#--------------------------------- Region Request Table --------------------------------------
class RegionRequest(Base):
    """A normal user asks a superuser to create a new region."""

    __tablename__ = "region_requests"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100))
    reason: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    requested_by_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE")
    )
    region_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("regions.id", ondelete="SET NULL"), nullable=True
    )
    reviewed_by_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    review_note: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    reviewed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    __table_args__ = (
        Index("ix_region_requests_status", "status"),
        Index("ix_region_requests_requested_by_id", "requested_by_id"),
    )


#--------------------------------- User Table -----------------------------------------------
class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    username: Mapped[str] = mapped_column(String(150), unique=True, index=True)
    password: Mapped[str] = mapped_column(String(255))
    is_active: Mapped[bool] = mapped_column(default=True)
    is_superuser: Mapped[bool] = mapped_column(default=False)
    # Bumped on password reset. Access tokens and WebSocket tickets carry the
    # value they were issued with, so older sessions stop working at once.
    token_version: Mapped[int] = mapped_column(default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())

    # many-to-many User <-> Group, through the UserGroup association table
    groups: Mapped[List["Group"]] = relationship(
        secondary="user_groups", back_populates="users"
    )
    # many-to-many User <-> Permission, through the UserPermission association table
    permissions: Mapped[List["Permission"]] = relationship(
        secondary="user_permissions", back_populates="users"
    )

    visibility: Mapped[VisibilityLevel] = mapped_column(
        SAEnum(VisibilityLevel), default=VisibilityLevel.nobody, server_default="nobody"
    )
    regions: Mapped[List["Region"]] = relationship(
        secondary="user_regions", back_populates="users"
    )

    def verify_password(self, plain: str) -> bool:
        # SHA-256 first (argon2 has a 72-byte-ish practical input limit and
        # pre-hashing makes long passwords safe). Not used as a password hash
        # on its own, so the "weak hash" warning does not apply.
        prehash = hashlib.sha256(plain.encode()).hexdigest()  # nosec B324
        return pwd_context.verify(prehash, self.password)

    @staticmethod
    def hash_password(password: str) -> str:
        prehash = hashlib.sha256(password.encode()).hexdigest()  # nosec B324
        return pwd_context.hash(prehash)


#--------------------------------- Password Reset Tokens --------------------------------------
class PasswordResetToken(Base):
    """Single-use token sent by email so a user can set a new password."""

    __tablename__ = "password_reset_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    # Only the SHA-256 hash of the token is stored. A database leak cannot be
    # used to reset passwords.
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


#---------------------------------- Permission Table ---------------------------------
class Permission(Base):
    __tablename__ = "permissions"

    id: Mapped[int] = mapped_column(primary_key=True)
    model_name: Mapped[str] = mapped_column(String(100))
    codename: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(255))
    description: Mapped[Optional[str]] = mapped_column(Text, nullable=True)

    groups: Mapped[List["Group"]] = relationship(
        secondary="group_permissions", back_populates="permissions"
    )
    users: Mapped[List["User"]] = relationship(
        secondary="user_permissions", back_populates="permissions"
    )


#---------------------------------- Groups Table ---------------------------------
class Group(Base):
    __tablename__ = "groups"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(150), unique=True, index=True)

    users: Mapped[List["User"]] = relationship(
        secondary="user_groups", back_populates="groups"
    )
    permissions: Mapped[List["Permission"]] = relationship(
        secondary="group_permissions", back_populates="groups"
    )


#---------------------------------- User Group Table ---------------------------------
class UserGroup(Base):
    __tablename__ = "user_groups"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id"), primary_key=True)

    # Postgres does not index foreign keys by itself. Without this, deleting a
    # group scans the whole link table.
    __table_args__ = (Index("ix_user_groups_group_id", "group_id"),)


#---------------------------------- Group Permissions Table -------------------------------
class GroupPermission(Base):
    __tablename__ = "group_permissions"

    group_id: Mapped[int] = mapped_column(ForeignKey("groups.id"), primary_key=True)
    permission_id: Mapped[int] = mapped_column(ForeignKey("permissions.id"), primary_key=True)

    __table_args__ = (Index("ix_group_permissions_permission_id", "permission_id"),)


#---------------------------------- User Permissions Table ---------------------------------
class UserPermission(Base):
    __tablename__ = "user_permissions"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    permission_id: Mapped[int] = mapped_column(ForeignKey("permissions.id"), primary_key=True)

    __table_args__ = (Index("ix_user_permissions_permission_id", "permission_id"),)

#------------------------------------ Chat --------------------------------------------------
class Conversation(Base):
    __tablename__ = "conversations"

    id: Mapped[int] = mapped_column(primary_key=True)
    type: Mapped[str] = mapped_column(String(20), default="direct") # direct, group(todo)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    members: Mapped[List["ConversationMember"]] = relationship(
        back_populates="conversation", cascade="all, delete-orphan"
    )

class ConversationMember(Base):
    __tablename__ = "conversation_member"

    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE"), primary_key=True
    )
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(20), default="member")
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    last_read_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    # When this member's app last received a message. A sender message with
    # sent_at <= this time shows the double tick (received).
    last_delivered_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), nullable=True)

    conversation: Mapped["Conversation"] = relationship(back_populates="members")
    user: Mapped["User"] = relationship()

    __table_args__ = (
        # The primary key is (conversation_id, user_id). Every chat list and
        # direct-chat lookup filters by user_id first, so it needs this index.
        Index("ix_conversation_member_user_id", "user_id"),
    )

class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    # No index=True here: ix_messages_conv_created_id below already starts with
    # conversation_id, so a separate single-column index only costs writes.
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    sender_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    content: Mapped[str] = mapped_column(Text)
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    # Stored per message, so a future "custom timer" feature is just a different
    # value here, no schema change needed.
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        # Covers "newest page of this conversation" (conversation_id = ?, sent_at DESC, id DESC)
        # and the older-than cursor: id < ?.
        Index(
            "ix_messages_conv_created_id",
            "conversation_id",
            "sent_at",
            "id",
        ),
        # Used by the purge task and by every "not expired yet" filter.
        Index("ix_messages_expires_at", "expires_at"),
        # Foreign key with ON DELETE CASCADE: without this index, deleting a
        # user scans the whole messages table to find that user's messages.
        Index("ix_messages_sender_id", "sender_id"),
    )
