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
from datetime import datetime, timezone
from html import escape
from urllib.parse import urlencode, urlparse

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.core.deps import get_current_user
from app.core.security import encrypt_token
from app.core.pkce import generate_pkce_pair, random_state
from app.models import User, SocialAccount, Platform, AccountStatus, OAuthState, PostTarget, AnalyticsSnapshot
from app.schemas.api import ConnectorOut, ConnectorUpdateIn, ManualConnectorIn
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


def _external_result_html(
    title: str,
    subtitle: str,
    success: bool,
    added_names: list[str] | None = None,
    updated_names: list[str] | None = None,
) -> HTMLResponse:
    """Self-contained confirmation page for OAuth completed in an incognito/external window."""
    badge_bg = "#ecfdf5" if success else "#fef2f2"
    badge_fg = "#047857" if success else "#b91c1c"
    badge_border = "#a7f3d0" if success else "#fecaca"
    icon = "&#10003;" if success else "&#10007;"

    items_html = ""
    for name in added_names or []:
        items_html += (
            f'<li style="padding:8px 12px;background:#ecfdf5;border:1px solid #a7f3d0;'
            f'border-radius:10px;color:#065f46;font-weight:600;margin-bottom:6px;">'
            f'+ Added: {escape(name)}</li>'
        )
    for name in updated_names or []:
        items_html += (
            f'<li style="padding:8px 12px;background:#fffbeb;border:1px solid #fde68a;'
            f'border-radius:10px;color:#92400e;font-weight:600;margin-bottom:6px;">'
            f'&#8635; Refreshed existing: {escape(name)}</li>'
        )
    list_block = f'<ul style="list-style:none;padding:0;margin:16px 0 0 0;text-align:left;">{items_html}</ul>' if items_html else ""

    body = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>{escape(title)} - SocialSuite</title>
</head>
<body style="margin:0;min-height:100vh;display:flex;align-items:center;justify-content:center;background:#f8fafc;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,sans-serif;padding:20px;">
  <div style="max-width:440px;width:100%;background:#ffffff;border:1px solid #e2e8f0;border-radius:20px;padding:32px;box-shadow:0 20px 40px rgba(15,23,42,0.08);text-align:center;">
    <div style="width:56px;height:56px;margin:0 auto 16px auto;border-radius:999px;background:{badge_bg};color:{badge_fg};border:1px solid {badge_border};display:flex;align-items:center;justify-content:center;font-size:26px;font-weight:700;">{icon}</div>
    <h1 style="margin:0 0 8px 0;font-size:22px;color:#0f172a;">{escape(title)}</h1>
    <p style="margin:0;font-size:14px;line-height:1.55;color:#475569;">{escape(subtitle)}</p>
    {list_block}
    <button onclick="window.close()" style="margin-top:22px;width:100%;padding:12px 16px;border:none;border-radius:12px;background:#4f46e5;color:#ffffff;font-size:14px;font-weight:600;cursor:pointer;">Close Window</button>
    <p style="margin:12px 0 0 0;font-size:12px;color:#94a3b8;">If the window does not close automatically, you can close this tab safely.</p>
  </div>
</body>
</html>"""
    return HTMLResponse(content=body, status_code=200)


@router.get("/{platform}/authorize")
def authorize(
    platform: str,
    request: Request,
    org_id: int = Query(...),
    redirect_uri: str | None = Query(default=None),
    mode: str | None = Query(default=None),
    external: bool = Query(default=False),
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
    raw_state = random_state()
    state = f"ext_{raw_state}" if external else raw_state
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
            state, code_challenge, redirect_uri=resolved_redirect_uri, mode=mode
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
    is_external = state.startswith("ext_")

    if not st or st.platform != platform:
        if is_external:
            return _external_result_html(
                "Authorization Link Expired",
                "This connection link has already been used or expired. Please generate a fresh link in SocialSuite.",
                success=False,
            )
        # Browser might double-request due to devtools/prefetch. Redirect gracefully.
        return RedirectResponse(url=f"{frontend_url}/connectors?connected={platform}", status_code=302)

    if error or not code:
        db.delete(st)
        db.commit()
        err_code = error or "missing_code"
        if is_external:
            return _external_result_html(
                f"{platform.title()} Authorization Cancelled",
                error_description or f"Could not complete {platform.title()} authorization ({err_code}).",
                success=False,
            )
        qs = urlencode({"error": err_code, "platform": platform})
        return RedirectResponse(url=f"{frontend_url}/connectors?{qs}", status_code=302)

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
        if is_external:
            return _external_result_html(
                f"{platform.title()} Connection Failed",
                f"OAuth exchange failed while connecting {platform.title()}. Please try again.",
                success=False,
            )
        qs = urlencode({"error": "oauth_failed", "platform": platform})
        return RedirectResponse(url=f"{frontend_url}/connectors?{qs}", status_code=302)

    if not accounts:
        print(f"[OAUTH WARNING] Platform {platform} returned no accounts.")
        db.delete(st)
        db.commit()
        if is_external:
            return _external_result_html(
                "No Account Found",
                f"No eligible {platform.title()} account or page was found for this login.",
                success=False,
            )
        qs = urlencode({"error": "no_account_found", "platform": platform})
        return RedirectResponse(url=f"{frontend_url}/connectors?{qs}", status_code=302)

    added_names: list[str] = []
    updated_names: list[str] = []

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
        prev_extra = dict(record.extra or {})
        merged_extra = dict(acc.extra or {})
        for meta_key in ("account_email", "label"):
            if prev_extra.get(meta_key):
                merged_extra[meta_key] = prev_extra[meta_key]
        merged_extra["auth_type"] = "oauth"
        record.extra = merged_extra
        label = acc.display_name or acc.external_id
        if not existing:
            db.add(record)
            added_names.append(label)
        else:
            updated_names.append(label)

    db.delete(st)  # one-time use
    db.commit()

    if is_external:
        if added_names:
            return _external_result_html(
                f"{platform.title()} Connected!",
                "You can close this window and return to SocialSuite — your new account will appear automatically.",
                success=True,
                added_names=added_names,
                updated_names=updated_names,
            )
        return _external_result_html(
            "Same Account Authorized",
            f"This {platform.title()} account was already connected, so its token was refreshed. To add a different account, sign in with that other account in this window.",
            success=True,
            updated_names=updated_names,
        )

    qs = urlencode({
        "connected": platform,
        "added": len(added_names),
        "updated": len(updated_names),
        "names": ", ".join(added_names or updated_names),
    })
    return RedirectResponse(url=f"{frontend_url}/connectors?{qs}", status_code=302)


def _serialize_connector(a: SocialAccount) -> ConnectorOut:
    extra = a.extra or {}
    return ConnectorOut(
        id=a.id,
        platform=a.platform.value,
        external_id=a.external_id,
        display_name=a.display_name,
        avatar_url=a.avatar_url,
        status=a.status.value,
        account_email=extra.get("account_email", ""),
        label=extra.get("label", ""),
        auth_type=extra.get("auth_type", "oauth"),
    )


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
    return [_serialize_connector(a) for a in accounts]


@router.post("/{platform}/manual", response_model=ConnectorOut)
def manual_connect(
    platform: str,
    payload: ManualConnectorIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Connect or update a social account dynamically using API credentials (token + account ID)."""
    try:
        plat_enum = Platform(platform.lower())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=f"Unsupported platform: {platform}") from exc

    external_id = payload.external_id.strip()
    access_token = payload.access_token.strip()
    display_name = payload.display_name.strip()
    if not external_id or not access_token or not display_name:
        raise HTTPException(
            status_code=400,
            detail="Display name, External Account ID, and Access Token are required.",
        )

    metrics = None
    if payload.verify:
        try:
            connector = get_connector(plat_enum.value)
            metrics = connector.fetch_metrics(access_token, external_id)
        except Exception as exc:
            raise HTTPException(
                status_code=400,
                detail=f"Could not verify {plat_enum.value.title()} credentials: {exc}",
            ) from exc

    existing = (
        db.query(SocialAccount)
        .filter(
            SocialAccount.organization_id == payload.org_id,
            SocialAccount.platform == plat_enum,
            SocialAccount.external_id == external_id,
        )
        .first()
    )
    record = existing or SocialAccount(
        organization_id=payload.org_id,
        platform=plat_enum,
        external_id=external_id,
    )
    record.display_name = display_name
    record.avatar_url = (payload.avatar_url or "").strip()
    record.status = AccountStatus.active
    record.access_token_enc = encrypt_token(access_token)
    if payload.refresh_token and payload.refresh_token.strip():
        record.refresh_token_enc = encrypt_token(payload.refresh_token.strip())

    extra = dict(record.extra or {})
    extra["auth_type"] = "manual"
    if payload.account_email and payload.account_email.strip():
        extra["account_email"] = payload.account_email.strip()
    if payload.label and payload.label.strip():
        extra["label"] = payload.label.strip()
    if plat_enum.value in ("facebook", "instagram"):
        extra["page_access_token"] = access_token
    record.extra = extra

    if not existing:
        db.add(record)
    db.commit()
    db.refresh(record)

    if metrics is not None:
        db.add(
            AnalyticsSnapshot(
                social_account_id=record.id,
                captured_at=datetime.now(timezone.utc).replace(tzinfo=None),
                followers=metrics.followers,
                likes=metrics.likes,
                comments=metrics.comments,
                shares=metrics.shares,
                impressions=metrics.impressions,
                watch_time_seconds=metrics.watch_time_seconds,
                demographics=metrics.demographics,
            )
        )
        db.commit()

    return _serialize_connector(record)


@router.patch("/{account_id}", response_model=ConnectorOut)
def update_connector(
    account_id: int,
    payload: ConnectorUpdateIn,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    acc = db.get(SocialAccount, account_id)
    if not acc:
        raise HTTPException(status_code=404, detail="Account not found")

    if payload.display_name is not None and payload.display_name.strip():
        acc.display_name = payload.display_name.strip()

    extra = dict(acc.extra or {})
    if payload.account_email is not None:
        email_val = payload.account_email.strip()
        if email_val:
            extra["account_email"] = email_val
        else:
            extra.pop("account_email", None)
    if payload.label is not None:
        label_val = payload.label.strip()
        if label_val:
            extra["label"] = label_val
        else:
            extra.pop("label", None)
    acc.extra = extra

    db.commit()
    db.refresh(acc)
    return _serialize_connector(acc)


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
