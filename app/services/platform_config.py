import logging
from typing import Optional, Dict, Any, List
from sqlalchemy.orm import Session

from app.config import settings
from app.database import SessionLocal
from app.models.platform_config import PlatformOAuthConfig
from app.core.security import encrypt_token, decrypt_token

logger = logging.getLogger(__name__)

# Supported platforms
SUPPORTED_PLATFORMS = [
    "facebook",
    "instagram",
    "linkedin",
    "x",
    "youtube",
    "pinterest",
    "google_analytics",
    "google_auth",
]

# In-memory cache: platform -> dict
_CONFIG_CACHE: Dict[str, Dict[str, Any]] = {}


def clear_config_cache(platform: Optional[str] = None):
    """Invalidates cache for a specific platform or all platforms."""
    global _CONFIG_CACHE
    if platform:
        _CONFIG_CACHE.pop(platform.lower(), None)
    else:
        _CONFIG_CACHE.clear()


def mask_secret(secret: Optional[str]) -> str:
    """Masks a client secret for secure UI display."""
    if not secret:
        return ""
    if len(secret) <= 8:
        return "•" * len(secret)
    return "•" * 8 + secret[-4:]


def get_platform_config(platform: str, db: Optional[Session] = None) -> Dict[str, Any]:
    """
    Retrieves the active OAuth credentials for a platform.
    Priority:
      1. In-memory cache
      2. Database (platform_oauth_configs table)
      3. Fallback to settings (.env) if database entry is missing
    """
    plat_key = platform.lower()
    if plat_key in _CONFIG_CACHE:
        return _CONFIG_CACHE[plat_key]

    close_db = False
    if db is None:
        try:
            db = SessionLocal()
            close_db = True
        except Exception:
            db = None

    config_data: Dict[str, Any] = {
        "platform": plat_key,
        "client_id": "",
        "client_secret": "",
        "redirect_uri": "",
        "extra": {},
        "is_active": True,
        "has_secret": False,
    }

    try:
        if db is not None:
            row = db.query(PlatformOAuthConfig).filter(PlatformOAuthConfig.platform == plat_key).first()
            if row:
                secret = ""
                if row.client_secret_enc:
                    try:
                        secret = decrypt_token(row.client_secret_enc)
                    except Exception as e:
                        logger.error(f"Failed to decrypt secret for {plat_key}: {e}")
                
                config_data = {
                    "platform": plat_key,
                    "client_id": row.client_id or "",
                    "client_secret": secret,
                    "redirect_uri": row.redirect_uri or "",
                    "extra": row.extra or {},
                    "is_active": row.is_active,
                    "has_secret": bool(secret),
                }
                _CONFIG_CACHE[plat_key] = config_data
                return config_data
    except Exception as e:
        logger.warning(f"Error querying platform config for {plat_key} from DB: {e}")
    finally:
        if close_db and db:
            db.close()

    # Fallback to .env / settings
    config_data = _get_fallback_from_env(plat_key)
    _CONFIG_CACHE[plat_key] = config_data
    return config_data


def _get_fallback_from_env(platform: str) -> Dict[str, Any]:
    """Fallback values read from app.config.settings (.env)"""
    p = platform.lower()
    if p == "facebook":
        return {
            "platform": "facebook",
            "client_id": settings.FACEBOOK_APP_ID,
            "client_secret": settings.FACEBOOK_APP_SECRET,
            "redirect_uri": settings.FACEBOOK_REDIRECT_URI,
            "extra": {},
            "is_active": bool(settings.FACEBOOK_APP_ID),
            "has_secret": bool(settings.FACEBOOK_APP_SECRET),
        }
    elif p == "instagram":
        return {
            "platform": "instagram",
            "client_id": settings.FACEBOOK_APP_ID,
            "client_secret": settings.FACEBOOK_APP_SECRET,
            "redirect_uri": settings.INSTAGRAM_REDIRECT_URI,
            "extra": {},
            "is_active": bool(settings.FACEBOOK_APP_ID),
            "has_secret": bool(settings.FACEBOOK_APP_SECRET),
        }
    elif p == "linkedin":
        return {
            "platform": "linkedin",
            "client_id": settings.LINKEDIN_CLIENT_ID,
            "client_secret": settings.LINKEDIN_CLIENT_SECRET,
            "redirect_uri": settings.LINKEDIN_REDIRECT_URI,
            "extra": {},
            "is_active": bool(settings.LINKEDIN_CLIENT_ID),
            "has_secret": bool(settings.LINKEDIN_CLIENT_SECRET),
        }
    elif p == "x":
        return {
            "platform": "x",
            "client_id": settings.X_CLIENT_ID,
            "client_secret": settings.X_CLIENT_SECRET,
            "redirect_uri": settings.X_REDIRECT_URI,
            "extra": {},
            "is_active": bool(settings.X_CLIENT_ID),
            "has_secret": bool(settings.X_CLIENT_SECRET),
        }
    elif p == "youtube":
        return {
            "platform": "youtube",
            "client_id": settings.YOUTUBE_CLIENT_ID,
            "client_secret": settings.YOUTUBE_CLIENT_SECRET,
            "redirect_uri": settings.YOUTUBE_REDIRECT_URI,
            "extra": {},
            "is_active": bool(settings.YOUTUBE_CLIENT_ID),
            "has_secret": bool(settings.YOUTUBE_CLIENT_SECRET),
        }
    elif p == "google_analytics":
        cid = settings.GOOGLE_ANALYTICS_CLIENT_ID or settings.YOUTUBE_CLIENT_ID
        csec = settings.GOOGLE_ANALYTICS_CLIENT_SECRET or settings.YOUTUBE_CLIENT_SECRET
        ruri = settings.GOOGLE_ANALYTICS_REDIRECT_URI or settings.YOUTUBE_REDIRECT_URI
        return {
            "platform": "google_analytics",
            "client_id": cid,
            "client_secret": csec,
            "redirect_uri": ruri,
            "extra": {},
            "is_active": bool(cid),
            "has_secret": bool(csec),
        }
    elif p == "pinterest":
        return {
            "platform": "pinterest",
            "client_id": settings.PINTEREST_APP_ID,
            "client_secret": settings.PINTEREST_APP_SECRET,
            "redirect_uri": settings.PINTEREST_REDIRECT_URI,
            "extra": {"environment": settings.PINTEREST_ENV or "sandbox"},
            "is_active": bool(settings.PINTEREST_APP_ID),
            "has_secret": bool(settings.PINTEREST_APP_SECRET),
        }
    elif p == "google_auth":
        return {
            "platform": "google_auth",
            "client_id": settings.GOOGLE_CLIENT_ID,
            "client_secret": "",
            "redirect_uri": "",
            "extra": {},
            "is_active": bool(settings.GOOGLE_CLIENT_ID),
            "has_secret": False,
        }
    return {
        "platform": p,
        "client_id": "",
        "client_secret": "",
        "redirect_uri": "",
        "extra": {},
        "is_active": False,
        "has_secret": False,
    }


def save_platform_config(
    db: Session,
    platform: str,
    client_id: str,
    client_secret: Optional[str] = None,
    redirect_uri: str = "",
    extra: Optional[dict] = None,
    is_active: bool = True,
) -> PlatformOAuthConfig:
    """
    Saves or updates the configuration for a platform in the database.
    If client_secret is None, the existing encrypted secret is preserved.
    """
    plat_key = platform.lower()
    row = db.query(PlatformOAuthConfig).filter(PlatformOAuthConfig.platform == plat_key).first()

    if not row:
        row = PlatformOAuthConfig(platform=plat_key)
        db.add(row)

    row.client_id = client_id.strip() if client_id else ""
    row.redirect_uri = redirect_uri.strip() if redirect_uri else ""
    row.is_active = is_active
    if extra is not None:
        row.extra = extra

    # Update secret only if explicitly provided
    if client_secret is not None and client_secret.strip():
        row.client_secret_enc = encrypt_token(client_secret.strip())

    db.commit()
    db.refresh(row)
    clear_config_cache(plat_key)
    return row


def get_all_configs_for_admin(db: Session) -> List[Dict[str, Any]]:
    """
    Returns config overview for all supported platforms for the Admin UI.
    Secrets are masked to prevent plaintext leakage.
    """
    rows = {r.platform: r for r in db.query(PlatformOAuthConfig).all()}
    result = []

    for plat in SUPPORTED_PLATFORMS:
        row = rows.get(plat)
        if row:
            secret = ""
            if row.client_secret_enc:
                try:
                    secret = decrypt_token(row.client_secret_enc)
                except Exception:
                    secret = ""
            result.append({
                "platform": plat,
                "client_id": row.client_id or "",
                "has_secret": bool(row.client_secret_enc),
                "client_secret_masked": mask_secret(secret),
                "redirect_uri": row.redirect_uri or "",
                "extra": row.extra or {},
                "is_active": row.is_active,
                "source": "database",
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            })
        else:
            # Show fallback or empty record
            fb = _get_fallback_from_env(plat)
            result.append({
                "platform": plat,
                "client_id": fb["client_id"],
                "has_secret": fb["has_secret"],
                "client_secret_masked": mask_secret(fb["client_secret"]),
                "redirect_uri": fb["redirect_uri"],
                "extra": fb["extra"],
                "is_active": fb["is_active"],
                "source": "env" if fb["client_id"] else "empty",
                "updated_at": None,
            })

    return result


def seed_configs_from_env(db: Session, overwrite: bool = False) -> int:
    """
    Reads existing .env/settings credentials and stores them into the database.
    Returns count of records seeded/updated.
    """
    count = 0
    for plat in SUPPORTED_PLATFORMS:
        existing = db.query(PlatformOAuthConfig).filter(PlatformOAuthConfig.platform == plat).first()
        if existing and not overwrite:
            continue

        fb = _get_fallback_from_env(plat)
        if fb["client_id"] or fb["client_secret"]:
            save_platform_config(
                db=db,
                platform=plat,
                client_id=fb["client_id"],
                client_secret=fb["client_secret"] if fb["client_secret"] else None,
                redirect_uri=fb["redirect_uri"],
                extra=fb["extra"],
                is_active=fb["is_active"],
            )
            count += 1
    return count
