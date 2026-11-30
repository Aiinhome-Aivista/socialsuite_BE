from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.core.deps import get_current_user, require_role
from app.models import (
    User, SocialAccount, AnalyticsSnapshot, Post, PostTarget, Approval,
    ApprovalStatus, PostStatus, TargetStatus, Role,
)
from app.services.publisher import _ensure_fresh_token
from app.services.connectors.registry import get_connector
from app.services.ai.content import generate_account_suggestions

router = APIRouter(tags=["analytics-approvals"])

@router.get("/analytics/summary")
def analytics_summary(
    org_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Latest snapshot per account + org totals. Fetches live metrics if stale."""
    accounts = db.query(SocialAccount).filter(SocialAccount.organization_id == org_id).all()
    per_account = []
    totals = {"followers": 0, "likes": 0, "impressions": 0, "watch_time_seconds": 0}
    
    now = datetime.now(timezone.utc)
    twelve_hours_ago = now - timedelta(hours=12)
    
    for a in accounts:
        latest = (
            db.query(AnalyticsSnapshot)
            .filter(AnalyticsSnapshot.social_account_id == a.id)
            .order_by(AnalyticsSnapshot.captured_at.desc())
            .first()
        )
        
        # If no snapshot or it's older than 12 hours, try to fetch a new one
        if not latest or (latest.captured_at.replace(tzinfo=timezone.utc) < twelve_hours_ago):
            try:
                connector = get_connector(a.platform.value)
                token = _ensure_fresh_token(db, a, connector)
                metrics = connector.fetch_metrics(token, a.external_id)
                
                new_snapshot = AnalyticsSnapshot(
                    social_account_id=a.id,
                    followers=metrics.followers,
                    likes=metrics.likes,
                    comments=metrics.comments,
                    shares=metrics.shares,
                    impressions=metrics.impressions,
                    watch_time_seconds=metrics.watch_time_seconds,
                    demographics=metrics.demographics,
                )
                db.add(new_snapshot)
                db.commit()
                db.refresh(new_snapshot)
                latest = new_snapshot
            except Exception as e:
                # If fetching fails (e.g., token revoked, network issue), just use old data if it exists
                # In production, we'd log this properly
                print(f"Failed to fetch metrics for {a.platform.value} account {a.id}: {e}")

        if latest:
            per_account.append({
                "account_id": a.id,
                "platform": a.platform.value,
                "display_name": a.display_name,
                "followers": latest.followers,
                "likes": latest.likes,
                "impressions": latest.impressions,
                "watch_time_seconds": latest.watch_time_seconds,
                "demographics": latest.demographics,
            })
            for k in totals:
                totals[k] += getattr(latest, k)
                
    return {"totals": totals, "accounts": per_account}


@router.get("/analytics/accounts/{account_id}/breakdown")
def account_breakdown(
    account_id: int,
    org_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Per-account post-level breakdown + AI comparison & next-post suggestions."""
    account = (
        db.query(SocialAccount)
        .filter(SocialAccount.id == account_id, SocialAccount.organization_id == org_id)
        .first()
    )
    if not account:
        raise HTTPException(status_code=404, detail="Social account not found")

    snapshots = (
        db.query(AnalyticsSnapshot)
        .filter(AnalyticsSnapshot.social_account_id == account.id)
        .order_by(AnalyticsSnapshot.captured_at.desc())
        .limit(30)
        .all()
    )
    latest_snap = snapshots[0] if snapshots else None

    account_metrics = {
        "account_id": account.id,
        "platform": account.platform.value,
        "display_name": account.display_name,
        "avatar_url": account.avatar_url,
        "followers": latest_snap.followers if latest_snap else 0,
        "likes": latest_snap.likes if latest_snap else 0,
        "impressions": latest_snap.impressions if latest_snap else 0,
    }

    rows = (
        db.query(PostTarget, Post)
        .join(Post, PostTarget.post_id == Post.id)
        .filter(
            PostTarget.social_account_id == account.id,
            Post.organization_id == org_id,
            PostTarget.status == TargetStatus.published,
        )
        .order_by(func.coalesce(PostTarget.published_at, Post.created_at).desc())
        .limit(25)
        .all()
    )

    ext_ids = [t.external_post_id for t, _ in rows if t.external_post_id]
    live_post_metrics = {}
    if ext_ids:
        try:
            connector = get_connector(account.platform.value)
            token = _ensure_fresh_token(db, account, connector)
            live_post_metrics = connector.fetch_post_metrics(token, account.external_id, ext_ids)
        except Exception as e:
            print(f"Failed to fetch post metrics for account {account.id}: {e}")

    def _followers_for_date(dt: datetime | None) -> int:
        if not snapshots:
            return 0
        if not dt:
            return snapshots[0].followers
        target_ts = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
        closest = min(
            snapshots,
            key=lambda s: abs(
                (s.captured_at.replace(tzinfo=timezone.utc) if s.captured_at.tzinfo is None else s.captured_at)
                - target_ts
            ),
        )
        return closest.followers

    posts_payload = []
    for target, post in rows:
        pub_dt = target.published_at or post.created_at
        live = live_post_metrics.get(target.external_post_id or "")
        posts_payload.append({
            "id": post.id,
            "target_id": target.id,
            "external_post_id": target.external_post_id,
            "body": post.body or "",
            "media": post.media or [],
            "link": post.link,
            "has_media": bool(post.media),
            "has_link": bool(post.link),
            "published_at": pub_dt.isoformat() if pub_dt else None,
            "followers": (live.followers if live and live.followers else _followers_for_date(pub_dt)),
            "impressions": live.impressions if live else 0,
            "likes": live.likes if live else 0,
            "comments": live.comments if live else 0,
            "shares": live.shares if live else 0,
            "metrics_source": "live" if live else "snapshot",
        })

    suggestions = generate_account_suggestions(
        org_id=org_id,
        platform=account.platform.value,
        display_name=account.display_name,
        account_metrics=account_metrics,
        posts=posts_payload,
    )

    return {
        "account": account_metrics,
        "posts": posts_payload,
        "suggestions": suggestions,
    }


# ---------------- Approvals ----------------
@router.post("/approvals/{post_id}/request")
def request_approval(
    post_id: int,
    assigned_to: int | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    post = db.get(Post, post_id)
    if not post:
        raise HTTPException(status_code=404, detail="Post not found")
    post.status = PostStatus.pending_approval
    db.add(Approval(post_id=post_id, requested_by=user.id, assigned_to=assigned_to))
    db.commit()
    return {"ok": True}


@router.post("/approvals/{approval_id}/decide")
def decide_approval(
    approval_id: int,
    approve: bool,
    comment: str | None = None,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    appr = db.get(Approval, approval_id)
    if not appr:
        raise HTTPException(status_code=404, detail="Approval not found")
    appr.status = ApprovalStatus.approved if approve else ApprovalStatus.rejected
    appr.comment = comment
    appr.decided_at = datetime.now(timezone.utc)

    post = db.get(Post, appr.post_id)
    if post:
        post.status = PostStatus.approved if approve else PostStatus.draft
    db.commit()
    return {"status": appr.status.value}
