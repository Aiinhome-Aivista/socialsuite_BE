from datetime import datetime
from pydantic import BaseModel, EmailStr
import pydantic


# ---- Auth ----
class RegisterIn(BaseModel):
    email: EmailStr
    password: str
    confirm_password: str | None = None
    full_name: str = ""
    organization_name: str = "My Workspace"


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"


class GoogleLoginIn(BaseModel):
    credential: str


# ---- AI ----
class CaptionIn(BaseModel):
    org_id: int
    brief: str
    platform: str = "instagram"
    tone: str = "friendly"


class HashtagIn(BaseModel):
    brief: str
    platform: str = "instagram"
    count: int = 10


class IdeasIn(BaseModel):
    org_id: int
    topic: str
    n: int = 5


class AnalysisIn(BaseModel):
    platform: str
    followers: int = 0
    likes: int = 0
    impressions: int = 0
    watch_time_seconds: int = 0
    demographics: dict = {}


# ---- Posts ----
class TargetIn(BaseModel):
    social_account_id: int
    platform: str


class PostTargetOut(BaseModel):
    id: int
    social_account_id: int
    platform: str
    account_name: str = ""
    status: str
    external_post_id: str | None = None
    error: str | None = None
    published_at: datetime | None = None

    @pydantic.field_serializer("published_at", when_used="json")
    def serialize_target_dt(self, dt: datetime | None) -> str | None:
        if dt:
            if dt.tzinfo is None:
                from datetime import timezone
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.isoformat()
        return None


class PostIn(BaseModel):
    org_id: int
    body: str = ""
    media: list[dict] = []
    link: str | None = None
    targets: list[TargetIn] = []
    scheduled_at: datetime | None = None   # if set -> schedule, else draft


class PostOut(BaseModel):
    id: int
    body: str
    media: list[dict] = []
    link: str | None = None
    status: str
    scheduled_at: datetime | None
    created_at: datetime
    targets: list[PostTargetOut] = []

    class Config:
        from_attributes = True

    @pydantic.field_serializer("scheduled_at", "created_at", when_used="json")
    def serialize_datetime(self, dt: datetime | None) -> str | None:
        if dt:
            if dt.tzinfo is None:
                from datetime import timezone
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.isoformat()
        return None


# ---- Connectors ----
class ManualConnectorIn(BaseModel):
    org_id: int
    display_name: str
    external_id: str
    access_token: str
    refresh_token: str | None = None
    account_email: str | None = None
    label: str | None = None
    avatar_url: str = ""
    verify: bool = True


class ConnectorUpdateIn(BaseModel):
    display_name: str | None = None
    account_email: str | None = None
    label: str | None = None


class ConnectorOut(BaseModel):
    id: int
    platform: str
    external_id: str = ""
    display_name: str
    avatar_url: str
    status: str
    account_email: str = ""
    label: str = ""
    auth_type: str = "oauth"

    class Config:
        from_attributes = True
