from datetime import datetime, timezone, timedelta

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.database import get_db
from app.core.deps import get_current_user, require_role
from app.models import (
    User, SocialAccount, AnalyticsSnapshot, Post, Approval,
    ApprovalStatus, PostStatus, Role, PostTarget, TargetStatus,
    PostMetricSnapshot, Membership,
)
from app.services.publisher import _ensure_fresh_token
from app.services.connectors.registry import get_connector
from app.services.ai.content import (
    generate_post_comparison_suggestions,
    generate_single_post_diagnosis,
)

router = APIRouter(tags=["analytics-approvals"])

_last_post_sync_at: dict[int, datetime] = {}


def _is_stale(captured_at: datetime | None, now_utc: datetime, max_age: timedelta) -> bool:
    """Return True if snapshot is missing, older than max_age, or has a local-time future skew."""
    if not captured_at:
        return True
    snap_utc = captured_at.replace(tzinfo=timezone.utc) if captured_at.tzinfo is None else captured_at
    return snap_utc < (now_utc - max_age) or snap_utc > (now_utc + timedelta(minutes=1))


def _count_published_posts(db: Session, org_id: int, account_id: int) -> int:
    """Count published PostTargets for a specific social account."""
    return (
        db.query(func.count(PostTarget.id))
        .join(Post, Post.id == PostTarget.post_id)
        .filter(
            Post.organization_id == org_id,
            PostTarget.social_account_id == account_id,
            PostTarget.status == TargetStatus.published,
        )
        .scalar()
        or 0
    )


def _sync_remote_posts(
    db: Session,
    org_id: int,
    account: SocialAccount,
    account_followers: int,
    force: bool = False,
) -> None:
    """Import existing posts/videos from the platform API if not already in PostTarget."""
    now = datetime.now(timezone.utc)
    last_sync = _last_post_sync_at.get(account.id)
    if not force and last_sync and (now - last_sync) < timedelta(minutes=5):
        return
    _last_post_sync_at[account.id] = now

    try:
        connector = get_connector(account.platform.value)
        token = _ensure_fresh_token(db, account, connector)
        api_token = (account.extra or {}).get("page_access_token") or token
        remote_posts = connector.fetch_posts(api_token, account.external_id, limit=25)
    except Exception as e:
        print(f"Failed to sync remote posts for {account.platform.value} account {account.id}: {e}")
        return

    if not remote_posts:
        return

    existing_ext_ids = {
        row[0]
        for row in db.query(PostTarget.external_post_id)
        .filter(
            PostTarget.social_account_id == account.id,
            PostTarget.external_post_id.isnot(None),
        )
        .all()
    }

    author_row = (
        db.query(Membership.user_id)
        .filter(Membership.organization_id == org_id)
        .first()
    )
    author_id = author_row[0] if author_row else 1
    now_naive = now.replace(tzinfo=None)
    added_any = False

    for rp in remote_posts:
        if not rp.external_post_id or rp.external_post_id in existing_ext_ids:
            continue
        existing_ext_ids.add(rp.external_post_id)
        pub_naive = rp.published_at or now_naive
        post = Post(
            organization_id=org_id,
            author_id=author_id,
            body=rp.body or "",
            media=rp.media or [],
            link=rp.link,
            status=PostStatus.published,
            created_at=pub_naive,
        )
        db.add(post)
        db.flush()

        target = PostTarget(
            post_id=post.id,
            social_account_id=account.id,
            platform=account.platform,
            status=TargetStatus.published,
            external_post_id=rp.external_post_id,
            published_at=pub_naive,
        )
        db.add(target)
        db.flush()

        db.add(
            PostMetricSnapshot(
                post_target_id=target.id,
                captured_at=now_naive,
                followers=account_followers,
                likes=rp.likes,
                comments=rp.comments,
                shares=rp.shares,
                impressions=rp.impressions,
            )
        )
        added_any = True

    if added_any:
        db.commit()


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
    max_age = timedelta(minutes=5)
    
    for a in accounts:
        latest = (
            db.query(AnalyticsSnapshot)
            .filter(AnalyticsSnapshot.social_account_id == a.id)
            .order_by(AnalyticsSnapshot.id.desc())
            .first()
        )
        
        # If no snapshot or it's older than 5 minutes, try to fetch a new one
        if not latest or _is_stale(latest.captured_at, now, max_age):
            try:
                connector = get_connector(a.platform.value)
                token = _ensure_fresh_token(db, a, connector)
                metrics = connector.fetch_metrics(token, a.external_id)
                
                new_snapshot = AnalyticsSnapshot(
                    social_account_id=a.id,
                    captured_at=now.replace(tzinfo=None),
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

        _sync_remote_posts(db, org_id, a, latest.followers if latest else 0)
        posts_count = _count_published_posts(db, org_id, a.id)

        extra = a.extra or {}
        per_account.append({
            "account_id": a.id,
            "platform": a.platform.value,
            "external_id": a.external_id,
            "display_name": a.display_name,
            "avatar_url": a.avatar_url,
            "status": a.status.value,
            "account_email": extra.get("account_email", ""),
            "label": extra.get("label", ""),
            "auth_type": extra.get("auth_type", "oauth"),
            "created_at": a.created_at.isoformat() if a.created_at else None,
            "followers": latest.followers if latest else 0,
            "likes": latest.likes if latest else 0,
            "impressions": latest.impressions if latest else 0,
            "watch_time_seconds": latest.watch_time_seconds if latest else 0,
            "demographics": latest.demographics if latest else {},
            "posts_count": posts_count,
        })
        
        if latest:
            for k in totals:
                totals[k] += getattr(latest, k)
                
    return {"totals": totals, "accounts": per_account}


def _closest_followers(snapshots: list[AnalyticsSnapshot], target_dt: datetime | None, fallback: int) -> int:
    """Return follower count from the account snapshot closest to target_dt."""
    if not snapshots:
        return fallback
    if not target_dt:
        return snapshots[0].followers
    target_utc = target_dt.replace(tzinfo=timezone.utc) if target_dt.tzinfo is None else target_dt
    best = min(
        snapshots,
        key=lambda s: abs((s.captured_at.replace(tzinfo=timezone.utc) - target_utc).total_seconds()),
    )
    return best.followers


def _get_account_breakdown_data(
    db: Session,
    account_id: int,
    org_id: int,
    days: int | None = 7,
    refresh_live: bool = True,
    max_live_refreshes: int = 5,
) -> dict:
    account = (
        db.query(SocialAccount)
        .filter(SocialAccount.id == account_id, SocialAccount.organization_id == org_id)
        .first()
    )
    if not account:
        raise HTTPException(status_code=404, detail="Social account not found")

    account_snapshots = (
        db.query(AnalyticsSnapshot)
        .filter(AnalyticsSnapshot.social_account_id == account.id)
        .order_by(AnalyticsSnapshot.id.desc())
        .all()
    )
    latest_acc_snap = account_snapshots[0] if account_snapshots else None
    account_followers = latest_acc_snap.followers if latest_acc_snap else 0

    if refresh_live:
        _sync_remote_posts(db, org_id, account, account_followers)

    now = datetime.now(timezone.utc)
    query = (
        db.query(PostTarget, Post)
        .join(Post, Post.id == PostTarget.post_id)
        .filter(
            Post.organization_id == org_id,
            PostTarget.social_account_id == account.id,
            PostTarget.status == TargetStatus.published,
        )
    )
    if days is not None and days > 0:
        cutoff = now - timedelta(days=days)
        query = query.filter(func.coalesce(PostTarget.published_at, Post.created_at) >= cutoff)

    rows = (
        query
        .order_by(func.coalesce(PostTarget.published_at, Post.created_at).desc())
        .limit(50)
        .all()
    )

    max_age = timedelta(minutes=5)
    connector = None
    token = None
    live_refreshes = 0

    posts_out = []
    for target, post in rows:
        post_snap = (
            db.query(PostMetricSnapshot)
            .filter(PostMetricSnapshot.post_target_id == target.id)
            .order_by(PostMetricSnapshot.id.desc())
            .first()
        )

        needs_refresh = not post_snap or _is_stale(post_snap.captured_at, now, max_age)
        if refresh_live and live_refreshes < max_live_refreshes and needs_refresh and target.external_post_id:
            live_refreshes += 1
            try:
                if connector is None:
                    connector = get_connector(account.platform.value)
                    token = _ensure_fresh_token(db, account, connector)
                post_token = (account.extra or {}).get("page_access_token") or token
                metrics = connector.fetch_post_metrics(post_token, account.external_id, target.external_post_id)
                if metrics is not None:
                    new_snap = PostMetricSnapshot(
                        post_target_id=target.id,
                        captured_at=now.replace(tzinfo=None),
                        followers=account_followers,
                        likes=metrics.likes,
                        comments=metrics.comments,
                        shares=metrics.shares,
                        impressions=metrics.impressions,
                    )
                    db.add(new_snap)
                    db.commit()
                    db.refresh(new_snap)
                    post_snap = new_snap
            except Exception as e:
                print(f"Failed to fetch post metrics for target {target.id}: {e}")
                live_refreshes = max_live_refreshes  # stop retrying failing API in this request

        pub_dt = target.published_at or post.created_at
        if pub_dt and pub_dt.tzinfo is None:
            pub_dt = pub_dt.replace(tzinfo=timezone.utc)

        followers_val = (
            _closest_followers(account_snapshots, pub_dt, account_followers)
            if account_snapshots
            else (post_snap.followers if post_snap else account_followers)
        )

        posts_out.append({
            "post_id": post.id,
            "post_target_id": target.id,
            "body": post.body,
            "media": post.media or [],
            "link": post.link,
            "published_at": pub_dt.isoformat() if pub_dt else None,
            "external_post_id": target.external_post_id,
            "followers": followers_val,
            "followers_gained": 0,
            "impressions": post_snap.impressions if post_snap else 0,
            "likes": post_snap.likes if post_snap else 0,
            "comments": post_snap.comments if post_snap else 0,
            "shares": post_snap.shares if post_snap else 0,
        })

    # Compute per-post follower gain (newest-first, so compare i against older post i+1)
    for idx in range(len(posts_out)):
        if idx + 1 < len(posts_out):
            posts_out[idx]["followers_gained"] = (
                posts_out[idx]["followers"] - posts_out[idx + 1]["followers"]
            )
        else:
            posts_out[idx]["followers_gained"] = 0

    comparison = None
    if len(posts_out) >= 2:
        latest_post = posts_out[0]
        prev_post = posts_out[1]
        comparison = {
            "latest_post_id": latest_post["post_id"],
            "previous_post_id": prev_post["post_id"],
            "followers_delta": latest_post["followers"] - prev_post["followers"],
            "impressions_delta": latest_post["impressions"] - prev_post["impressions"],
            "likes_delta": latest_post["likes"] - prev_post["likes"],
        }

    return {
        "account": {
            "account_id": account.id,
            "platform": account.platform.value,
            "display_name": account.display_name,
            "avatar_url": account.avatar_url,
            "followers": account_followers,
            "likes": latest_acc_snap.likes if latest_acc_snap else 0,
            "impressions": latest_acc_snap.impressions if latest_acc_snap else 0,
            "posts_count": len(posts_out),
        },
        "posts": posts_out,
        "comparison": comparison,
    }


@router.get("/analytics/accounts/{account_id}/breakdown")
def account_breakdown(
    account_id: int,
    org_id: int,
    days: int = 7,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Per-post breakdown (followers, impressions, likes) for a specific social account."""
    return _get_account_breakdown_data(db, account_id, org_id, days=days if days > 0 else None)


@router.post("/analytics/accounts/{account_id}/suggestions")
def account_post_suggestions(
    account_id: int,
    org_id: int,
    days: int = 7,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """AI comparison with previous post & improvement suggestions for upcoming posts."""
    data = _get_account_breakdown_data(
        db, account_id, org_id, days=days if days > 0 else None, refresh_live=False
    )
    acc = data["account"]
    return generate_post_comparison_suggestions(
        platform=acc["platform"],
        display_name=acc["display_name"],
        account_metrics={
            "followers": acc["followers"],
            "likes": acc["likes"],
            "impressions": acc["impressions"],
            "posts_count": acc["posts_count"],
        },
        posts=data["posts"],
    )


def _serialize_post_with_metrics(
    target: PostTarget,
    post: Post,
    post_snap: PostMetricSnapshot | None,
    account_snapshots: list[AnalyticsSnapshot],
    account_followers: int,
) -> dict:
    pub_dt = target.published_at or post.created_at
    if pub_dt and pub_dt.tzinfo is None:
        pub_dt = pub_dt.replace(tzinfo=timezone.utc)

    followers_val = (
        _closest_followers(account_snapshots, pub_dt, account_followers)
        if account_snapshots
        else (post_snap.followers if post_snap else account_followers)
    )
    return {
        "post_id": post.id,
        "post_target_id": target.id,
        "body": post.body,
        "media": post.media or [],
        "link": post.link,
        "published_at": pub_dt.isoformat() if pub_dt else None,
        "external_post_id": target.external_post_id,
        "followers": followers_val,
        "impressions": post_snap.impressions if post_snap else 0,
        "likes": post_snap.likes if post_snap else 0,
        "comments": post_snap.comments if post_snap else 0,
        "shares": post_snap.shares if post_snap else 0,
    }


def _get_single_post_trends_data(
    db: Session, account_id: int, post_target_id: int, org_id: int, refresh_live: bool = True
) -> dict:
    account = (
        db.query(SocialAccount)
        .filter(SocialAccount.id == account_id, SocialAccount.organization_id == org_id)
        .first()
    )
    if not account:
        raise HTTPException(status_code=404, detail="Social account not found")

    row = (
        db.query(PostTarget, Post)
        .join(Post, Post.id == PostTarget.post_id)
        .filter(
            PostTarget.id == post_target_id,
            PostTarget.social_account_id == account.id,
            Post.organization_id == org_id,
        )
        .first()
    )
    if not row:
        raise HTTPException(status_code=404, detail="Published post target not found")

    target, post = row

    account_snapshots = (
        db.query(AnalyticsSnapshot)
        .filter(AnalyticsSnapshot.social_account_id == account.id)
        .order_by(AnalyticsSnapshot.id.desc())
        .all()
    )
    latest_acc_snap = account_snapshots[0] if account_snapshots else None
    account_followers = latest_acc_snap.followers if latest_acc_snap else 0

    history_snaps = (
        db.query(PostMetricSnapshot)
        .filter(PostMetricSnapshot.post_target_id == target.id)
        .order_by(PostMetricSnapshot.captured_at.asc())
        .all()
    )

    now = datetime.now(timezone.utc)
    max_age = timedelta(minutes=5)
    latest_post_snap = history_snaps[-1] if history_snaps else None

    needs_refresh = not latest_post_snap or _is_stale(latest_post_snap.captured_at, now, max_age)
    if refresh_live and needs_refresh and target.external_post_id:
        try:
            connector = get_connector(account.platform.value)
            token = _ensure_fresh_token(db, account, connector)
            post_token = (account.extra or {}).get("page_access_token") or token
            metrics = connector.fetch_post_metrics(post_token, account.external_id, target.external_post_id)
            if metrics is not None:
                new_snap = PostMetricSnapshot(
                    post_target_id=target.id,
                    captured_at=now.replace(tzinfo=None),
                    followers=account_followers,
                    likes=metrics.likes,
                    comments=metrics.comments,
                    shares=metrics.shares,
                    impressions=metrics.impressions,
                )
                db.add(new_snap)
                db.commit()
                db.refresh(new_snap)
                history_snaps.append(new_snap)
                latest_post_snap = new_snap
        except Exception as e:
            print(f"Failed to refresh post trends for target {target.id}: {e}")

    post_data = _serialize_post_with_metrics(
        target, post, latest_post_snap, account_snapshots, account_followers
    )

    # Find the immediately preceding published post on this account
    all_targets = (
        db.query(PostTarget, Post)
        .join(Post, Post.id == PostTarget.post_id)
        .filter(
            Post.organization_id == org_id,
            PostTarget.social_account_id == account.id,
            PostTarget.status == TargetStatus.published,
        )
        .order_by(func.coalesce(PostTarget.published_at, Post.created_at).desc(), PostTarget.id.desc())
        .limit(50)
        .all()
    )

    prev_data = None
    for idx, (t_item, p_item) in enumerate(all_targets):
        if t_item.id == target.id and idx + 1 < len(all_targets):
            prev_t, prev_p = all_targets[idx + 1]
            prev_snap = (
                db.query(PostMetricSnapshot)
                .filter(PostMetricSnapshot.post_target_id == prev_t.id)
                .order_by(PostMetricSnapshot.captured_at.desc())
                .first()
            )
            prev_data = _serialize_post_with_metrics(
                prev_t, prev_p, prev_snap, account_snapshots, account_followers
            )
            break

    comparison = None
    if prev_data:
        comparison = {
            "previous_post_id": prev_data["post_id"],
            "followers_delta": post_data["followers"] - prev_data["followers"],
            "impressions_delta": post_data["impressions"] - prev_data["impressions"],
            "likes_delta": post_data["likes"] - prev_data["likes"],
        }

    history = [
        {
            "captured_at": (
                s.captured_at.replace(tzinfo=timezone.utc).isoformat()
                if s.captured_at.tzinfo is None
                else s.captured_at.isoformat()
            ),
            "followers": s.followers or account_followers,
            "impressions": s.impressions,
            "likes": s.likes,
            "comments": s.comments,
            "shares": s.shares,
        }
        for s in history_snaps
    ]
    if not history:
        history = [
            {
                "captured_at": post_data["published_at"] or now.isoformat(),
                "followers": post_data["followers"],
                "impressions": post_data["impressions"],
                "likes": post_data["likes"],
                "comments": post_data["comments"],
                "shares": post_data["shares"],
            }
        ]

    return {
        "account": {
            "account_id": account.id,
            "platform": account.platform.value,
            "display_name": account.display_name,
            "followers": account_followers,
            "likes": latest_acc_snap.likes if latest_acc_snap else 0,
            "impressions": latest_acc_snap.impressions if latest_acc_snap else 0,
        },
        "post": post_data,
        "previous_post": prev_data,
        "comparison": comparison,
        "history": history,
    }


@router.get("/analytics/accounts/{account_id}/posts/{post_target_id}/trends")
def single_post_trends(
    account_id: int,
    post_target_id: int,
    org_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Per-post snapshot history & comparison with the immediately preceding post."""
    return _get_single_post_trends_data(db, account_id, post_target_id, org_id)


@router.post("/analytics/accounts/{account_id}/posts/{post_target_id}/suggestions")
def single_post_suggestions(
    account_id: int,
    post_target_id: int,
    org_id: int,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Per-post trend diagnosis & recovery suggestions compared with the previous post."""
    data = _get_single_post_trends_data(db, account_id, post_target_id, org_id, refresh_live=False)
    acc = data["account"]
    return generate_single_post_diagnosis(
        platform=acc["platform"],
        display_name=acc["display_name"],
        account_metrics={
            "followers": acc["followers"],
            "likes": acc["likes"],
            "impressions": acc["impressions"],
        },
        current_post=data["post"],
        previous_post=data["previous_post"],
    )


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
