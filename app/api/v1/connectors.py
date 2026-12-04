"""
Connector management.

Flow:
  GET    /connectors/{platform}/authorize?org_id=  -> {redirect_url}
  GET    /connectors/{platform}/callback?code&state -> stores encrypted tokens
  GET    /connectors?org_id=                        -> list connected accounts
  DELETE /connectors/{account_id}                   -> disconnect

A row in `oauth_states` is created when the flow starts and consumed on
callback. It carries org_id/user_id and (for X) the PKCE code_verifier, so the
flow is safe across multiple gunicorn workers and restarts.
"""
from urllib.parse import urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import RedirectResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.core.deps import get_current_user
from app.core.security import encrypt_token
from app.core.pkce import generate_pkce_pair, random_state
from app.models import User, SocialAccount, Platform, AccountStatus, OAuthState, PostTarget, AnalyticsSnapshot
from app.schemas.api import ConnectorOut
from app.services.connectors.registry import get_connector
from app.services.platform_config import get_platform_config

router = APIRouter(prefix="/connectors", tags=["connectors"])


def _resolve_redirect_uri(cfg: dict, request: Request, requested_uri: str | None = None) -> str:
    """
    Pick the best matching OAuth redirect_uri from the configured list:
      1. Explicit ?redirect_uri=... query param (must exist in configured URIs).
      2. URI matching the incoming request's scheme + host (X-Forwarded-* or Host).
      3. URI matching the incoming request's host regardless of scheme.
      4. URI matching the Origin header host (for proxied dev setups).
      5. Primary configured redirect_uri fallback.
    """
    all_uris: list[str] = cfg.get("redirect_uris") or (
        [cfg["redirect_uri"]] if cfg.get("redirect_uri") else []
    )
    if not all_uris:
        return ""

    if requested_uri:
        req_clean = requested_uri.strip()
        if req_clean not in all_uris:
            raise HTTPException(
                status_code=400,
                detail="Requested redirect_uri is not configured for this platform.",
            )
        return req_clean

    fwd_host = request.headers.get("x-forwarded-host", "").split(",")[0].strip()
    fwd_proto = request.headers.get("x-forwarded-proto", "").split(",")[0].strip()
    host = (fwd_host or request.headers.get("host", "")).strip().lower()
    proto = (fwd_proto or request.url.scheme).strip().lower()

    if host:
        for uri in all_uris:
            parsed = urlparse(uri)
            if parsed.scheme.lower() == proto and parsed.netloc.lower() == host:
                return uri
        for uri in all_uris:
            parsed = urlparse(uri)
            if parsed.netloc.lower() == host:
                return uri

    origin = (request.headers.get("origin") or "").strip()
    if origin:
        origin_host = urlparse(origin).netloc.lower()
        if origin_host:
            for uri in all_uris:
                if urlparse(uri).netloc.lower() == origin_host:
                    return uri

    return cfg.get("redirect_uri") or all_uris[0]


def _resolve_frontend_origin(request: Request) -> str:
    """Determine which configured frontend origin initiated the OAuth flow."""
    allowed = [o.strip().rstrip("/") for o in settings.FRONTEND_ORIGIN.split(",") if o.strip()]
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    if origin and (
        origin in allowed
        or (settings.ENV.lower() == "development" and origin.startswith(("http://localhost:", "http://127.0.0.1:")))
    ):
        return origin
    return allowed[0] if allowed else "http://localhost:3000"


@router.get("/{platform}/authorize")
def authorize(
    platform: str,
    request: Request,
    org_id: int = Query(...),
    redirect_uri: str | None = Query(default=None),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    cfg = get_platform_config(platform, db=db)
    if not cfg.get("is_active"):
        raise HTTPException(
            status_code=400,
            detail=f"{platform.title()} connector is disabled or not configured in Admin Panel.",
        )
    has_redirect = bool(cfg.get("redirect_uri") or cfg.get("redirect_uris"))
    if not cfg.get("client_id") or not has_redirect:
        raise HTTPException(
            status_code=400,
            detail=f"{platform.title()} OAuth credentials are incomplete in Admin Panel.",
        )

    resolved_redirect_uri = _resolve_redirect_uri(cfg, request, redirect_uri)
    frontend_origin = _resolve_frontend_origin(request)

    connector = get_connector(platform)
    state = random_state()
    code_verifier = code_challenge = None
    if connector.uses_pkce:
        code_verifier, code_challenge = generate_pkce_pair()

    db.add(OAuthState(
        state=state,
        platform=platform,
        organization_id=org_id,
        user_id=user.id,
        code_verifier=code_verifier,
        redirect_uri=resolved_redirect_uri,
        frontend_origin=frontend_origin,
    ))
    db.commit()

    return {
        "redirect_url": connector.authorize_url(
            state, code_challenge, redirect_uri=resolved_redirect_uri
        ),
        "redirect_uri": resolved_redirect_uri,
    }


@router.get("/{platform}/callback")
def callback(
    platform: str,
    state: str,
    code: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
    db: Session = Depends(get_db),
):
    st = db.query(OAuthState).filter(OAuthState.state == state).first()
    default_frontend = settings.FRONTEND_ORIGIN.split(",")[0].strip() or "http://localhost:3000"
    frontend_url = (st.frontend_origin if st and st.frontend_origin else default_frontend).rstrip("/")

    if not st or st.platform != platform:
        # Browser might double-request due to devtools/prefetch. Redirect gracefully.
        return RedirectResponse(url=f"{frontend_url}/connectors?connected={platform}", status_code=302)
        
    if error or not code:
        db.delete(st)
        db.commit()
        return RedirectResponse(url=f"{frontend_url}/connectors?error={error or 'missing_code'}", status_code=302)

    org_id = st.organization_id
    code_verifier = st.code_verifier
    resolved_redirect_uri = st.redirect_uri or get_platform_config(platform, db=db).get("redirect_uri") or None

    connector = get_connector(platform)
    try:
        token = connector.exchange_code(code, code_verifier, redirect_uri=resolved_redirect_uri)
        accounts = connector.fetch_accounts(token)
    except Exception as e:
        import traceback
        print(f"[OAUTH ERROR] Failed to connect platform {platform}: {e}")
        traceback.print_exc()
        db.delete(st)
        db.commit()
        return RedirectResponse(url=f"{frontend_url}/connectors?error=oauth_failed", status_code=302)
    
    if not accounts:
        print(f"[OAUTH WARNING] Platform {platform} returned no accounts.")
        db.delete(st)
        db.commit()
        return RedirectResponse(url=f"{frontend_url}/connectors?error=no_account_found", status_code=302)

    for acc in accounts:
        existing = (
            db.query(SocialAccount)
            .filter(
                SocialAccount.organization_id == org_id,
                SocialAccount.platform == Platform(platform),
                SocialAccount.external_id == acc.external_id,
            )
            .first()
        )
        record = existing or SocialAccount(
            organization_id=org_id,
            platform=Platform(platform),
            external_id=acc.external_id,
        )
        record.display_name = acc.display_name
        record.avatar_url = acc.avatar_url
        record.status = AccountStatus.active
        record.access_token_enc = encrypt_token(token.access_token)
        record.refresh_token_enc = (
            encrypt_token(token.refresh_token) if token.refresh_token else None
        )
        record.token_expires_at = token.expires_at
        record.extra = acc.extra
        if not existing:
            db.add(record)

    db.delete(st)  # one-time use
    db.commit()

    return RedirectResponse(url=f"{frontend_url}/connectors?connected={platform}", status_code=302)


@router.get("", response_model=list[ConnectorOut])
def list_connectors(
    org_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    accounts = (
        db.query(SocialAccount)
        .filter(SocialAccount.organization_id == org_id)
        .all()
    )
    return [
        ConnectorOut(
            id=a.id, platform=a.platform.value, display_name=a.display_name,
            avatar_url=a.avatar_url, status=a.status.value,
        )
        for a in accounts
    ]


@router.delete("/{account_id}")
def disconnect(
    account_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    acc = db.get(SocialAccount, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="Account not found")

    # Delete referencing post targets and analytics snapshots to avoid FK constraint failures
    for t in db.query(PostTarget).filter(PostTarget.social_account_id == account_id).all():
        db.delete(t)
    for s in db.query(AnalyticsSnapshot).filter(AnalyticsSnapshot.social_account_id == account_id).all():
        db.delete(s)

    db.delete(acc)
    db.commit()
    return {"ok": True}
