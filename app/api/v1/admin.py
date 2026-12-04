from datetime import datetime, timezone
from typing import Optional
from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, EmailStr
from sqlalchemy import func, text
from sqlalchemy.orm import Session

from app.database import get_db, SessionLocal
from app.models import (
    User,
    Organization,
    Membership,
    SocialAccount,
    Post,
    PostTarget,
    PostStatus,
    TargetStatus,
    AccountStatus,
    Platform,
    Role,
    LLMConnection,
)
from app.core.security import hash_password, verify_password, create_access_token, decode_access_token
from app.core.deps import get_current_user
from app.services.publisher import _publish_target, publish_post

router = APIRouter(prefix="/admin", tags=["admin"])


# ---------- Dependencies ----------
def get_current_admin(user: User = Depends(get_current_user)) -> User:
    if not user.is_superadmin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Superadmin privileges required.",
        )
    return user


# ---------- Schemas ----------
class AdminLoginIn(BaseModel):
    email: EmailStr
    password: str


class AdminUserStatusIn(BaseModel):
    is_active: bool


class AdminResetPasswordIn(BaseModel):
    new_password: str


class AdminChangePasswordIn(BaseModel):
    current_password: str
    new_password: str


# ---------- Auth Endpoints ----------
@router.post("/login")
def admin_login(payload: AdminLoginIn, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == payload.email).first()
    if not user or not verify_password(payload.password, user.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This administrator account has been disabled.",
        )
    if not user.is_superadmin:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. This account does not have administrator privileges.",
        )

    token = create_access_token(
        str(user.id),
        extra={"email": user.email, "is_superadmin": True},
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "user": {
            "id": user.id,
            "email": user.email,
            "full_name": user.full_name,
            "is_superadmin": user.is_superadmin,
        },
    }


@router.get("/me")
def admin_me(admin: User = Depends(get_current_admin)):
    return {
        "id": admin.id,
        "email": admin.email,
        "full_name": admin.full_name,
        "is_superadmin": admin.is_superadmin,
        "created_at": admin.created_at,
    }


@router.post("/change-password")
def change_admin_password(
    payload: AdminChangePasswordIn,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    if not verify_password(payload.current_password, admin.hashed_password):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Current password is incorrect.",
        )
    if len(payload.new_password) < 6:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be at least 6 characters.",
        )
    if payload.new_password == payload.current_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="New password must be different from current password.",
        )

    admin.hashed_password = hash_password(payload.new_password)
    db.commit()
    return {"message": "Administrator password updated successfully."}


@router.get("/health")
def admin_health(authorization: str = Header(default="")):
    """Check API and database connectivity without querying User in DB."""
    if not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Could not validate credentials",
        )
    token = authorization.split(" ", 1)[1]
    payload = decode_access_token(token)
    if not payload or not payload.get("is_superadmin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Access denied. Superadmin privileges required.",
        )

    db_connected = False
    db = SessionLocal()
    try:
        db.execute(text("SELECT 1"))
        db_connected = True
    except Exception:
        db_connected = False
    finally:
        db.close()

    return {
        "api": True,
        "database": db_connected,
    }


# ---------- 1. Overview Endpoints ----------
@router.get("/overview")
def get_overview(admin: User = Depends(get_current_admin), db: Session = Depends(get_db)):
    total_users = db.query(func.count(User.id)).filter(User.is_superadmin == False).scalar() or 0
    active_users = (
        db.query(func.count(User.id))
        .filter(User.is_active == True, User.is_superadmin == False)
        .scalar()
        or 0
    )
    total_social_accounts = db.query(func.count(SocialAccount.id)).scalar() or 0
    active_social_accounts = (
        db.query(func.count(SocialAccount.id))
        .filter(SocialAccount.status == AccountStatus.active)
        .scalar()
        or 0
    )

    total_posts = db.query(func.count(Post.id)).scalar() or 0
    published_posts = (
        db.query(func.count(Post.id)).filter(Post.status == PostStatus.published).scalar() or 0
    )
    scheduled_posts = (
        db.query(func.count(Post.id)).filter(Post.status == PostStatus.scheduled).scalar() or 0
    )
    failed_posts = (
        db.query(func.count(Post.id)).filter(Post.status == PostStatus.failed).scalar() or 0
    )
    draft_posts = (
        db.query(func.count(Post.id)).filter(Post.status == PostStatus.draft).scalar() or 0
    )

    # Social accounts breakdown by platform
    platform_rows = (
        db.query(SocialAccount.platform, func.count(SocialAccount.id))
        .group_by(SocialAccount.platform)
        .all()
    )
    platform_distribution = {p.value: count for p, count in platform_rows}

    # Recent 5 posts
    recent_posts_query = (
        db.query(Post)
        .order_by(Post.created_at.desc())
        .limit(5)
        .all()
    )
    recent_posts = []
    for post in recent_posts_query:
        author = db.get(User, post.author_id)
        recent_posts.append({
            "id": post.id,
            "body": post.body[:120] if post.body else "",
            "status": post.status.value,
            "created_at": post.created_at.isoformat() if post.created_at else None,
            "scheduled_at": post.scheduled_at.isoformat() if post.scheduled_at else None,
            "author_email": author.email if author else "Unknown",
            "targets": [
                {"platform": t.platform.value, "status": t.status.value} for t in post.targets
            ],
        })

    # Recent 5 registered users (exclude superadmins)
    recent_users_query = (
        db.query(User)
        .filter(User.is_superadmin == False)
        .order_by(User.created_at.desc())
        .limit(5)
        .all()
    )
    recent_users = [
        {
            "id": u.id,
            "email": u.email,
            "full_name": u.full_name,
            "is_active": u.is_active,
            "is_superadmin": u.is_superadmin,
            "created_at": u.created_at.isoformat() if u.created_at else None,
        }
        for u in recent_users_query
    ]

    return {
        "stats": {
            "total_users": total_users,
            "active_users": active_users,
            "total_social_accounts": total_social_accounts,
            "active_social_accounts": active_social_accounts,
            "total_posts": total_posts,
            "published_posts": published_posts,
            "scheduled_posts": scheduled_posts,
            "failed_posts": failed_posts,
            "draft_posts": draft_posts,
        },
        "platform_distribution": platform_distribution,
        "recent_posts": recent_posts,
        "recent_users": recent_users,
    }


# ---------- 2. Users Management Endpoints ----------
@router.get("/users")
def get_users(
    search: Optional[str] = None,
    limit: int = 10,
    skip: int = 0,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    query = db.query(User).filter(User.is_superadmin == False)
    if search:
        search_filter = f"%{search.strip()}%"
        query = query.filter(
            (User.email.ilike(search_filter)) | (User.full_name.ilike(search_filter))
        )
    total = query.count()
    users = query.order_by(User.created_at.desc()).offset(skip).limit(limit).all()

    result = []
    for u in users:
        # Count user's posts
        post_count = db.query(func.count(Post.id)).filter(Post.author_id == u.id).scalar() or 0
        
        # Count connected accounts through memberships
        accounts_count = (
            db.query(func.count(SocialAccount.id))
            .join(Membership, Membership.organization_id == SocialAccount.organization_id)
            .filter(Membership.user_id == u.id)
            .scalar()
            or 0
        )

        result.append({
            "id": u.id,
            "email": u.email,
            "full_name": u.full_name,
            "is_active": u.is_active,
            "is_superadmin": u.is_superadmin,
            "created_at": u.created_at.isoformat() if u.created_at else None,
            "posts_count": post_count,
            "accounts_count": accounts_count,
        })
    return {"total": total, "items": result}


@router.patch("/users/{user_id}/status")
def toggle_user_status(
    user_id: int,
    payload: AdminUserStatusIn,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    if user_id == admin.id:
        raise HTTPException(
            status_code=400,
            detail="You cannot deactivate your own administrator account.",
        )
    target_user = db.get(User, user_id)
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")

    target_user.is_active = payload.is_active
    db.commit()
    return {"message": f"User {'activated' if payload.is_active else 'blocked'} successfully"}


@router.post("/users/{user_id}/reset-password")
def reset_user_password(
    user_id: int,
    payload: AdminResetPasswordIn,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    target_user = db.get(User, user_id)
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")
    if len(payload.new_password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters")

    target_user.hashed_password = hash_password(payload.new_password)
    db.commit()
    return {"message": "Password reset successfully"}


@router.delete("/users/{user_id}")
def delete_user(
    user_id: int,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    if user_id == admin.id:
        raise HTTPException(
            status_code=400,
            detail="You cannot delete your own administrator account.",
        )
    target_user = db.get(User, user_id)
    if not target_user:
        raise HTTPException(status_code=404, detail="User not found")

    # Clean up memberships
    db.query(Membership).filter(Membership.user_id == user_id).delete()
    # Delete user
    db.delete(target_user)
    db.commit()
    return {"message": "User deleted successfully"}


# ---------- 3. Posts & Queue Endpoints ----------
@router.get("/posts")
def get_admin_posts(
    status_filter: Optional[str] = Query(None, alias="status"),
    user_id: Optional[int] = Query(None, alias="user_id"),
    search: Optional[str] = None,
    limit: int = 50,
    skip: int = 0,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    query = db.query(Post)
    if user_id:
        query = query.filter(Post.author_id == user_id)

    if status_filter and status_filter.lower() != "all":
        try:
            enum_status = PostStatus(status_filter.lower())
            query = query.filter(Post.status == enum_status)
        except ValueError:
            pass

    if search:
        search_filter = f"%{search.strip()}%"
        query = query.filter(Post.body.ilike(search_filter))

    total = query.count()
    posts = query.order_by(Post.created_at.desc()).offset(skip).limit(limit).all()

    items = []
    for p in posts:
        author = db.get(User, p.author_id)
        targets_list = []
        for t in p.targets:
            account = db.get(SocialAccount, t.social_account_id)
            targets_list.append({
                "id": t.id,
                "platform": t.platform.value,
                "status": t.status.value,
                "error": t.error,
                "external_post_id": t.external_post_id,
                "published_at": t.published_at.isoformat() if t.published_at else None,
                "account_display_name": account.display_name if account else "",
                "account_avatar_url": account.avatar_url if account else "",
            })

        items.append({
            "id": p.id,
            "body": p.body,
            "media": p.media or [],
            "link": p.link,
            "status": p.status.value,
            "scheduled_at": p.scheduled_at.isoformat() if p.scheduled_at else None,
            "created_at": p.created_at.isoformat() if p.created_at else None,
            "author_id": p.author_id,
            "author_email": author.email if author else "Unknown",
            "author_name": author.full_name if author else "",
            "targets": targets_list,
        })

    return {"total": total, "items": items}


@router.post("/posts/targets/{target_id}/retry")
def retry_post_target(
    target_id: int,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    target = db.get(PostTarget, target_id)
    if not target:
        raise HTTPException(status_code=404, detail="Post target not found")

    post = db.get(Post, target.post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    _publish_target(db, target, post)
    
    # Check if all targets are published to update post status
    statuses = {t.status for t in post.targets}
    if TargetStatus.published in statuses and TargetStatus.failed not in statuses:
        post.status = PostStatus.published
    elif TargetStatus.published in statuses:
        post.status = PostStatus.published
    else:
        post.status = PostStatus.failed
    db.commit()

    return {
        "target_id": target.id,
        "status": target.status.value,
        "error": target.error,
        "post_status": post.status.value,
    }


@router.post("/posts/{post_id}/retry")
def retry_entire_post(
    post_id: int,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    post = db.get(Post, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")

    for target in post.targets:
        if target.status == TargetStatus.failed or target.status == TargetStatus.pending:
            _publish_target(db, target, post)

    statuses = {t.status for t in post.targets}
    if TargetStatus.published in statuses and TargetStatus.failed not in statuses:
        post.status = PostStatus.published
    elif TargetStatus.published in statuses:
        post.status = PostStatus.published
    else:
        post.status = PostStatus.failed
    db.commit()

    return {"message": "Post retry execution completed", "post_status": post.status.value}


@router.delete("/posts/{post_id}")
def delete_admin_post(
    post_id: int,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    post = db.get(Post, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    db.delete(post)
    db.commit()
    return {"message": "Post deleted successfully"}


# ---------- 4. Social Accounts Endpoints ----------
@router.get("/social-accounts")
def get_admin_social_accounts(
    platform: Optional[str] = None,
    status_filter: Optional[str] = Query(None, alias="status"),
    search: Optional[str] = None,
    limit: int = 6,
    skip: int = 0,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    query = db.query(SocialAccount)
    if platform and platform.lower() != "all":
        try:
            enum_platform = Platform(platform.lower())
            query = query.filter(SocialAccount.platform == enum_platform)
        except ValueError:
            pass

    if status_filter and status_filter.lower() != "all":
        try:
            enum_status = AccountStatus(status_filter.lower())
            query = query.filter(SocialAccount.status == enum_status)
        except ValueError:
            pass

    if search:
        search_filter = f"%{search.strip()}%"
        query = query.filter(
            (SocialAccount.display_name.ilike(search_filter))
            | (SocialAccount.external_id.ilike(search_filter))
        )

    total = query.count()
    accounts = query.order_by(SocialAccount.created_at.desc()).offset(skip).limit(limit).all()

    result = []
    for acc in accounts:
        # Find organization and member details
        org = db.get(Organization, acc.organization_id)
        owner_membership = (
            db.query(Membership)
            .filter(
                Membership.organization_id == acc.organization_id,
                Membership.role == Role.owner,
            )
            .first()
        )
        owner_user = db.get(User, owner_membership.user_id) if owner_membership else None

        result.append({
            "id": acc.id,
            "organization_id": acc.organization_id,
            "organization_name": org.name if org else "Unknown",
            "owner_email": owner_user.email if owner_user else "N/A",
            "owner_name": owner_user.full_name if owner_user else "N/A",
            "platform": acc.platform.value,
            "external_id": acc.external_id,
            "display_name": acc.display_name,
            "avatar_url": acc.avatar_url,
            "status": acc.status.value,
            "token_expires_at": (
                acc.token_expires_at.isoformat() if acc.token_expires_at else None
            ),
            "created_at": acc.created_at.isoformat() if acc.created_at else None,
        })

    return {"total": total, "items": result}


@router.delete("/social-accounts/{account_id}")
def delete_admin_social_account(
    account_id: int,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    account = db.get(SocialAccount, account_id)
    if not account:
        raise HTTPException(status_code=404, detail="Social account not found")

    db.delete(account)
    db.commit()
    return {"message": "Social account disconnected and removed successfully"}


# ---------- 5. LLM & AI Engine Endpoints (Database-Driven, Multi-Provider) ----------
from app.services.ai.llm_manager import execute_llm_call, llm_client


class LLMTestIn(BaseModel):
    provider: str = "gemini"  # "gemini", "openai", "mistral", "groq", "anthropic", "local"
    model: str = "gemini-1.5-flash"
    api_key: Optional[str] = ""
    base_url: Optional[str] = ""


class LLMConnectIn(BaseModel):
    provider: str
    model: str
    api_key: Optional[str] = ""
    base_url: Optional[str] = ""


def _mask_api_key(key: Optional[str]) -> str:
    if not key:
        return ""
    if len(key) <= 8:
        return "****"
    return key[:4] + "..." + key[-4:]


@router.get("/llm/status")
@router.get("/llm/config")
def get_llm_status(
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    active_conn = db.query(LLMConnection).filter(LLMConnection.is_active == True).first()
    all_conns = db.query(LLMConnection).order_by(LLMConnection.updated_at.desc()).all()

    active_data = None
    if active_conn:
        active_data = {
            "id": active_conn.id,
            "provider": active_conn.provider,
            "model": active_conn.model,
            "api_key": active_conn.api_key or "",
            "api_key_masked": _mask_api_key(active_conn.api_key),
            "base_url": active_conn.base_url or "",
            "is_active": True,
            "latency_ms": active_conn.latency_ms,
            "last_tested_at": active_conn.last_tested_at.isoformat() if active_conn.last_tested_at else None,
            "updated_at": active_conn.updated_at.isoformat() if active_conn.updated_at else None,
        }

    return {
        "is_connected": active_conn is not None,
        "active_connection": active_data,
        "connections": [
            {
                "id": c.id,
                "provider": c.provider,
                "model": c.model,
                "api_key": c.api_key or "",
                "api_key_masked": _mask_api_key(c.api_key),
                "base_url": c.base_url or "",
                "is_active": c.is_active,
                "latency_ms": c.latency_ms,
                "last_tested_at": c.last_tested_at.isoformat() if c.last_tested_at else None,
            }
            for c in all_conns
        ],
    }


@router.post("/llm/test-connection")
def test_llm_connection(
    payload: LLMTestIn,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    import time

    start_time = time.time()
    try:
        sample_resp = execute_llm_call(
            provider=payload.provider,
            model=payload.model,
            api_key=payload.api_key,
            base_url=payload.base_url,
            system="You are an AI system test probe.",
            user="Respond with 'Connection active' in 2 words.",
            max_tokens=20,
        )
        latency_ms = int((time.time() - start_time) * 1000)
        return {
            "success": True,
            "provider": payload.provider,
            "model": payload.model,
            "latency_ms": latency_ms,
            "sample_response": sample_resp,
            "message": f"Successfully verified live connection to {payload.provider.upper()} ({payload.model}) in {latency_ms}ms!",
        }
    except Exception as e:
        latency_ms = int((time.time() - start_time) * 1000)
        raise HTTPException(
            status_code=400,
            detail=f"Connection test to {payload.provider.upper()} failed ({latency_ms}ms): {str(e)}",
        )


@router.post("/llm/connect")
def connect_llm(
    payload: LLMConnectIn,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    import time

    # 1. Live verify the connection credentials first
    start_time = time.time()
    try:
        sample_resp = execute_llm_call(
            provider=payload.provider,
            model=payload.model,
            api_key=payload.api_key,
            base_url=payload.base_url,
            system="You are an AI system test probe.",
            user="Respond with 'Connection active' in 2 words.",
            max_tokens=20,
        )
        latency_ms = int((time.time() - start_time) * 1000)
    except Exception as e:
        latency_ms = int((time.time() - start_time) * 1000)
        raise HTTPException(
            status_code=400,
            detail=f"Cannot connect: Live test to {payload.provider.upper()} failed ({latency_ms}ms): {str(e)}",
        )

    # 2. Deactivate any currently active connection in database (only 1 active at a time)
    db.query(LLMConnection).update({"is_active": False}, synchronize_session=False)

    # 3. Check if matching provider+model already exists in DB, update or insert
    existing = (
        db.query(LLMConnection)
        .filter(
            LLMConnection.provider == payload.provider.lower(),
            LLMConnection.model == payload.model,
        )
        .first()
    )

    now = datetime.now()
    if existing:
        existing.api_key = payload.api_key
        existing.base_url = payload.base_url
        existing.is_active = True
        existing.latency_ms = latency_ms
        existing.last_tested_at = now
        conn = existing
    else:
        conn = LLMConnection(
            provider=payload.provider.lower(),
            model=payload.model,
            api_key=payload.api_key,
            base_url=payload.base_url,
            is_active=True,
            latency_ms=latency_ms,
            last_tested_at=now,
        )
        db.add(conn)

    db.commit()
    db.refresh(conn)

    return {
        "success": True,
        "message": f"{payload.provider.upper()} ({payload.model}) is now actively connected for the entire application!",
        "connection": {
            "id": conn.id,
            "provider": conn.provider,
            "model": conn.model,
            "base_url": conn.base_url,
            "latency_ms": conn.latency_ms,
            "is_active": True,
            "sample_response": sample_resp,
        },
    }


@router.post("/llm/disconnect")
def disconnect_llm(
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    db.query(LLMConnection).update({"is_active": False}, synchronize_session=False)
    db.commit()
    return {
        "success": True,
        "message": "LLM connection disconnected. All AI features across the application are now offline.",
    }


@router.delete("/llm/connections/{conn_id}")
def delete_llm_connection(
    conn_id: int,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    conn = db.get(LLMConnection, conn_id)
    if not conn:
        raise HTTPException(status_code=404, detail="LLM connection not found")
    db.delete(conn)
    db.commit()
    return {"success": True, "message": "Connection record removed successfully"}


# ---------- 6. Platform OAuth & Credentials Management (Database-Driven) ----------
from app.services.platform_config import (
    get_all_configs_for_admin,
    save_platform_config,
    get_platform_config,
    SUPPORTED_PLATFORMS,
)


class PlatformConfigIn(BaseModel):
    client_id: str = ""
    client_secret: Optional[str] = None
    redirect_uri: Optional[str] = ""
    redirect_uris: Optional[list[str]] = None
    extra: Optional[dict] = None
    is_active: bool = True


@router.get("/platforms/configs")
def list_platform_configs(
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Lists all supported social platform OAuth configurations with masked secrets."""
    return get_all_configs_for_admin(db)


@router.put("/platforms/configs/{platform}")
def update_platform_config(
    platform: str,
    payload: PlatformConfigIn,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Saves or updates credentials for a social platform."""
    plat_key = platform.lower()
    if plat_key not in SUPPORTED_PLATFORMS:
        raise HTTPException(
            status_code=400,
            detail=f"Unsupported platform: {platform}. Supported: {', '.join(SUPPORTED_PLATFORMS)}",
        )

    saved = save_platform_config(
        db=db,
        platform=plat_key,
        client_id=payload.client_id,
        client_secret=payload.client_secret,
        redirect_uri=payload.redirect_uri or "",
        redirect_uris=payload.redirect_uris,
        extra=payload.extra,
        is_active=payload.is_active,
    )
    all_uris = (saved.extra or {}).get("redirect_uris") or ([saved.redirect_uri] if saved.redirect_uri else [])
    return {
        "success": True,
        "message": f"{platform.title()} configuration updated successfully.",
        "platform": saved.platform,
        "is_active": saved.is_active,
        "has_secret": bool(saved.client_secret_enc),
        "redirect_uri": saved.redirect_uri,
        "redirect_uris": all_uris,
    }


@router.post("/platforms/configs/{platform}/toggle")
def toggle_platform_active(
    platform: str,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Toggles active/inactive status for a platform connector."""
    from app.models.platform_config import PlatformOAuthConfig
    from app.services.platform_config import clear_config_cache

    plat_key = platform.lower()
    row = db.query(PlatformOAuthConfig).filter(PlatformOAuthConfig.platform == plat_key).first()
    if not row:
        row = PlatformOAuthConfig(platform=plat_key, is_active=False)
        db.add(row)
    else:
        row.is_active = not row.is_active

    db.commit()
    clear_config_cache(plat_key)
    return {"success": True, "platform": plat_key, "is_active": row.is_active}


@router.post("/platforms/configs/{platform}/test")
def test_platform_config(
    platform: str,
    admin: User = Depends(get_current_admin),
    db: Session = Depends(get_db),
):
    """Tests if platform credentials and redirect URIs are configured correctly."""
    plat_key = platform.lower()
    cfg = get_platform_config(plat_key, db=db)

    issues = []
    if not cfg.get("client_id"):
        issues.append("Client ID / App ID is missing.")
    if not cfg.get("client_secret") and plat_key != "google_auth":
        issues.append("Client Secret is missing.")
    uris = cfg.get("redirect_uris") or ([cfg["redirect_uri"]] if cfg.get("redirect_uri") else [])
    if not uris and plat_key != "google_auth":
        issues.append("At least one Redirect URI / Callback URL is required.")
    elif plat_key != "google_auth":
        invalid_uris = [u for u in uris if not (u.startswith("http://") or u.startswith("https://"))]
        if invalid_uris:
            issues.append(f"Invalid Redirect URI format: {', '.join(invalid_uris)}.")

    if issues:
        return {
            "success": False,
            "status": "incomplete",
            "message": "Configuration incomplete: " + " ".join(issues),
            "issues": issues,
        }

    return {
        "success": True,
        "status": "configured",
        "message": f"{platform.title()} credentials format and configuration appear valid.",
    }


