from datetime import datetime
from sqlalchemy import String, Boolean, DateTime, Text, JSON, func
from sqlalchemy.orm import Mapped, mapped_column

from app.database import Base


class PlatformOAuthConfig(Base):
    """
    Stores platform OAuth and application credentials dynamically in database.
    Secrets are Fernet-encrypted at rest using TOKEN_ENCRYPTION_KEY.
    """
    __tablename__ = "platform_oauth_configs"

    id: Mapped[int] = mapped_column(primary_key=True)
    platform: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    # Platforms: facebook, instagram, linkedin, x, youtube, pinterest, google_analytics, google_auth

    client_id: Mapped[str] = mapped_column(String(255), default="")
    client_secret_enc: Mapped[str | None] = mapped_column(Text, nullable=True)  # Fernet encrypted
    redirect_uri: Mapped[str] = mapped_column(String(500), default="")
    
    extra: Mapped[dict] = mapped_column(JSON, default=dict)  # environment, scopes, etc.
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), onupdate=func.now())
