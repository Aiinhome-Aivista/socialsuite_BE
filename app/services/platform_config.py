import logging
from typing import Optional, Dict, Any, List, Tuple
from sqlalchemy.orm import Session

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


def normalize_redirect_uris(
    redirect_uri: str = "",
    redirect_uris: Optional[List[str]] = None,
) -> Tuple[str, List[str]]:
    """
    Normalizes primary redirect_uri and a deduplicated list of redirect_uris.
    Ensures the primary redirect_uri is always included in the list.
    """
    seen: set[str] = set()
    cleaned: List[str] = []
    for raw in (redirect_uris or []):
        uri = (raw or "").strip()
        if uri and uri not in seen:
            seen.add(uri)
            cleaned.append(uri)

    primary = (redirect_uri or "").strip()
    if primary:
        if primary not in seen:
            cleaned.insert(0, primary)
    elif cleaned:
        primary = cleaned[0]

    return primary, cleaned


def get_platform_config(platform: str, db: Optional[Session] = None) -> Dict[str, Any]:
    """
    Retrieves the active OAuth credentials for a platform from database.
    Priority:
      1. In-memory cache
      2. Database (platform_oauth_configs table)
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
        "redirect_uris": [],
        "extra": {},
        "is_active": False,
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

                extra_dict = dict(row.extra or {})
                primary_uri, all_uris = normalize_redirect_uris(
                    row.redirect_uri or "",
                    extra_dict.get("redirect_uris"),
                )

                config_data = {
                    "platform": plat_key,
                    "client_id": row.client_id or "",
                    "client_secret": secret,
                    "redirect_uri": primary_uri,
                    "redirect_uris": all_uris,
                    "extra": extra_dict,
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

    return config_data


def save_platform_config(
    db: Session,
    platform: str,
    client_id: str,
    client_secret: Optional[str] = None,
    redirect_uri: str = "",
    extra: Optional[dict] = None,
    is_active: bool = True,
    redirect_uris: Optional[List[str]] = None,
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

    existing_extra = dict(row.extra or {})
    source_uris = redirect_uris if redirect_uris is not None else existing_extra.get("redirect_uris")
    primary_uri, all_uris = normalize_redirect_uris(redirect_uri, source_uris)

    merged_extra = dict(existing_extra)
    if extra is not None:
        merged_extra.update(extra)
    merged_extra["redirect_uris"] = all_uris

    row.client_id = client_id.strip() if client_id else ""
    row.redirect_uri = primary_uri
    row.is_active = is_active
    row.extra = merged_extra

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
            extra_dict = dict(row.extra or {})
            primary_uri, all_uris = normalize_redirect_uris(
                row.redirect_uri or "",
                extra_dict.get("redirect_uris"),
            )
            result.append({
                "platform": plat,
                "client_id": row.client_id or "",
                "has_secret": bool(row.client_secret_enc),
                "client_secret_masked": mask_secret(secret),
                "redirect_uri": primary_uri,
                "redirect_uris": all_uris,
                "extra": extra_dict,
                "is_active": row.is_active,
                "source": "database",
                "updated_at": row.updated_at.isoformat() if row.updated_at else None,
            })
        else:
            result.append({
                "platform": plat,
                "client_id": "",
                "has_secret": False,
                "client_secret_masked": "",
                "redirect_uri": "",
                "redirect_uris": [],
                "extra": {},
                "is_active": False,
                "source": "empty",
                "updated_at": None,
            })

    return result
