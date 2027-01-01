from pydantic import BaseModel, ConfigDict, EmailStr, Field
from typing import List, Optional
from datetime import datetime

class UserCreate(BaseModel):
    email: EmailStr
    username: str = Field(min_length=5, max_length=150)
    password: str = Field(min_length=8, max_length=128)


class UserOut(BaseModel):
    id: int
    email: EmailStr
    username: str
    created_at: datetime
    is_superuser: bool

    model_config = ConfigDict(from_attributes=True)


class UserListOut(UserOut):
    groups: List[str] = Field(default_factory=list)
    permissions: List[str] = Field(default_factory=list)


class UserLogin(BaseModel):
    username: str
    password: str

class LoginResponse(BaseModel):
    access_token: str
    token_type: str
    user_id: int
    username: str
    groups: List[str]
    permissions: List[str]
    is_superuser: bool


#------------------- Password reset -------------------------------
class PasswordResetRequest(BaseModel):
    email: EmailStr


class PasswordResetRequestOut(BaseModel):
    message: str
    # Only filled when EXPOSE_PASSWORD_RESET_LINK is on and no mail server is
    # configured (local development).
    reset_link: Optional[str] = None


class PasswordResetValidateOut(BaseModel):
    valid: bool


class PasswordResetConfirm(BaseModel):
    token: str = Field(min_length=16, max_length=256)
    new_password: str = Field(min_length=8, max_length=128)


class PasswordResetDoneOut(BaseModel):
    message: str

class ProfileResponse(BaseModel):
    id: int
    email: EmailStr
    username: str
    created_at: datetime
    is_superuser: bool
    groups: List[str]
    permissions: List[str]
    model_config = ConfigDict(from_attributes=True)


class GroupOut(BaseModel):
    id: int
    name: str

    model_config = ConfigDict(from_attributes=True)

class UpdateUserGroups(BaseModel):
    group_ids: List[int]

class UserDetailOut(BaseModel):
    id: int
    username: str
    email: EmailStr
    created_at: datetime
    is_active: bool
    is_superuser: bool
    groups: List[str]

class UpdateUserBasic(BaseModel):
    username: str
    email: str

class UpdateActiveStatus(BaseModel):
    is_active: bool
    
class UpdateSuperuserStatus(BaseModel):
    is_superuser: bool
#------------------ GROUPS ----------------------------
class GroupDetailOut(BaseModel):
    id: int
    name: str
    permissions: List[str]

class CreateGroup(BaseModel):
    name: str
    permission_ids: List[int] = Field(default_factory=list)

#-------------------- Permissions ------------------------
class PermissionOut(BaseModel):
    id: int
    codename: str
    name: str
    model_name: str
    description: Optional[str] = None

class CreatePermission(BaseModel):
    codename: str
    name: str
    model_name: str
    description: Optional[str] = None

#------------------- Regions -------------------------------
class RegionOut(BaseModel):
    id: int
    name: str

    model_config = ConfigDict(from_attributes=True)

class RegionCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)


class RegionRequestCreate(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    reason: Optional[str] = Field(default=None, max_length=500)


class RegionRequestReview(BaseModel):
    note: Optional[str] = Field(default=None, max_length=500)


class RegionRequestOut(BaseModel):
    id: int
    name: str
    reason: Optional[str] = None
    status: str
    requested_by_id: int
    requested_by_username: str
    region_id: Optional[int] = None
    reviewed_by_id: Optional[int] = None
    reviewed_by_username: Optional[str] = None
    review_note: Optional[str] = None
    created_at: datetime
    reviewed_at: Optional[datetime] = None


class VisibilityUpdate(BaseModel):
    visibility: str
    region_ids: List[int] = Field(default_factory=list)

class MyVisibilityOut(BaseModel):
    visibility: str
    regions: List[RegionOut]

#------------------ Chat ------------------------------------
class ChatUserOut(BaseModel):
    id: int
    username: str

    model_config = ConfigDict(from_attributes=True)

class MessageOut(BaseModel):
    id: int
    conversation_id: int
    sender_id: int
    content: str
    sent_at: datetime
    expires_at: datetime

    model_config = ConfigDict(from_attributes=True)

class MessagePage(BaseModel):
    items: List[MessageOut]
    has_more: bool = False
    next_cursor: Optional[int] = None

class ConversationOut(BaseModel):
    id: int
    type: str
    other_user: ChatUserOut
    last_message: Optional[MessageOut] = None
    unread_count: int = 0
    # Lets the UI render the double-tick "delivered" and "read" receipts
    # without another call.
    other_last_delivered_at: Optional[datetime] = None
    other_last_read_at: Optional[datetime] = None
    # False when the two users' visibility or region settings no longer match,
    # so the UI disables sending until they match again.
    can_send: bool = True
    send_block_reason: Optional[str] = None

class OpenDirectRequest(BaseModel):
    user_id: int

class HealthResponse(BaseModel):
    response: str