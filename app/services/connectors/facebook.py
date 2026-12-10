"""
Facebook (Pages) connector — reference implementation of the connector contract.

NOTE: This uses the Meta Graph API. To go live you must create a Meta app,
request the pages_manage_posts / pages_read_engagement / read_insights
permissions, and pass Meta's App Review. The same code structure applies to
Instagram (via the linked IG Business account on the Graph API).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from urllib.parse import urlencode

import httpx
from tenacity import retry, stop_after_attempt, wait_exponential

from app.services.connectors.base import (
    BaseConnector, TokenBundle, RemoteAccount, MetricsBundle, RemotePost,
)
from app.services.platform_config import get_platform_config

GRAPH = "https://graph.facebook.com/v21.0"


class FacebookConnector(BaseConnector):
    platform = "facebook"

    def authorize_url(
        self,
        state: str,
        code_challenge: str | None = None,
        redirect_uri: str | None = None,
        mode: str | None = None,
    ) -> str:
        cfg = get_platform_config("facebook")
        params = {
            "client_id": cfg["client_id"],
            "redirect_uri": redirect_uri or cfg["redirect_uri"],
            "state": state,
            "scope": "pages_show_list,pages_manage_posts,pages_read_engagement,read_insights",
        }
        if mode in ("rerequest", "reauthenticate"):
            params["auth_type"] = mode
        return "https://www.facebook.com/v21.0/dialog/oauth?" + urlencode(params)

    def exchange_code(
        self,
        code: str,
        code_verifier: str | None = None,
        redirect_uri: str | None = None,
    ) -> TokenBundle:
        cfg = get_platform_config("facebook")
        with httpx.Client(timeout=30) as c:
            r = c.get(f"{GRAPH}/oauth/access_token", params={
                "client_id": cfg["client_id"],
                "client_secret": cfg["client_secret"],
                "redirect_uri": redirect_uri or cfg["redirect_uri"],
                "code": code,
            })
            r.raise_for_status()
            data = r.json()
        expires = None
        if "expires_in" in data:
            expires = datetime.now(timezone.utc) + timedelta(seconds=data["expires_in"])
        return TokenBundle(access_token=data["access_token"], expires_at=expires)

    def fetch_accounts(self, token: TokenBundle) -> list[RemoteAccount]:
        out = []
        next_url: str | None = f"{GRAPH}/me/accounts"
        params: dict | None = {
            "access_token": token.access_token,
            "fields": "id,name,picture,access_token",
            "limit": 100,
        }
        with httpx.Client(timeout=30) as c:
            while next_url:
                r = c.get(next_url, params=params)
                r.raise_for_status()
                body = r.json()
                for p in body.get("data", []):
                    out.append(RemoteAccount(
                        external_id=p["id"],
                        display_name=p.get("name", ""),
                        avatar_url=p.get("picture", {}).get("data", {}).get("url", ""),
                        # Page access token is what we actually publish with
                        extra={"page_access_token": p.get("access_token", "")},
                    ))
                next_url = body.get("paging", {}).get("next")
                params = None
        return out

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(min=1, max=8))
    def publish(self, access_token, external_id, body, media, link) -> str:
        # access_token here should be the PAGE token (stored in account.extra)
        with httpx.Client(timeout=60) as c:
            if media:
                m = media[0]
                if m.get("type") == "video":
                    import os
                    file_name = m["url"].split("/")[-1]
                    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
                    file_path = os.path.join(base_dir, "uploads", file_name)
                    with open(file_path, "rb") as f:
                        video_bytes = f.read()
                        
                    r = c.post(f"{GRAPH}/{external_id}/videos", data={
                        "access_token": access_token,
                        "description": body,
                    }, files={"source": (file_name, video_bytes, "video/mp4")})
                else:
                    import os
                    file_name = m["url"].split("/")[-1]
                    base_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
                    file_path = os.path.join(base_dir, "uploads", file_name)
                    with open(file_path, "rb") as f:
                        image_bytes = f.read()

                    r = c.post(f"{GRAPH}/{external_id}/photos", data={
                        "access_token": access_token,
                        "caption": body,
                    }, files={"source": (file_name, image_bytes, "image/jpeg")})
            else:
                payload = {"access_token": access_token, "message": body}
                if link:
                    payload["link"] = link
                r = c.post(f"{GRAPH}/{external_id}/feed", data=payload)
            r.raise_for_status()
            return r.json().get("id", "")

    def fetch_metrics(self, access_token, external_id) -> MetricsBundle:
        with httpx.Client(timeout=30) as c:
            # Follower count
            r = c.get(f"{GRAPH}/{external_id}", params={
                "access_token": access_token,
                "fields": "followers_count,fan_count",
            })
            r.raise_for_status()
            d = r.json()
            followers = d.get("followers_count") or d.get("fan_count", 0)

            # Total likes: sum reactions across the 25 most recent posts
            total_likes = 0
            try:
                posts_r = c.get(f"{GRAPH}/{external_id}/posts", params={
                    "access_token": access_token,
                    "fields": "reactions.summary(true)",
                    "limit": 25,
                })
                posts_r.raise_for_status()
                for post in posts_r.json().get("data", []):
                    total_likes += post.get("reactions", {}).get("summary", {}).get("total_count", 0)
            except Exception:
                pass  # like count is best-effort

        return MetricsBundle(followers=followers, likes=total_likes)

    def fetch_post_metrics(self, access_token: str, external_id: str, external_post_id: str) -> MetricsBundle | None:
        with httpx.Client(timeout=5) as c:
            r = c.get(f"{GRAPH}/{external_post_id}", params={
                "access_token": access_token,
                "fields": "reactions.summary(true),comments.summary(true),shares",
            })
            r.raise_for_status()
            d = r.json()
            likes = d.get("reactions", {}).get("summary", {}).get("total_count", 0)
            comments = d.get("comments", {}).get("summary", {}).get("total_count", 0)
            shares = d.get("shares", {}).get("count", 0)

            impressions = 0
            try:
                ins = c.get(f"{GRAPH}/{external_post_id}/insights", params={
                    "access_token": access_token,
                    "metric": "post_impressions",
                })
                if ins.status_code == 200:
                    data = ins.json().get("data", [])
                    if data and data[0].get("values"):
                        impressions = data[0]["values"][0].get("value", 0)
            except Exception:
                pass
            return MetricsBundle(likes=likes, comments=comments, shares=shares, impressions=impressions)

    def fetch_posts(self, access_token: str, external_id: str, limit: int = 25) -> list[RemotePost]:
        with httpx.Client(timeout=10) as c:
            r = c.get(
                f"{GRAPH}/{external_id}/posts",
                params={
                    "access_token": access_token,
                    "fields": "id,message,created_time,permalink_url,reactions.summary(true),comments.summary(true),shares",
                    "limit": limit,
                },
            )
            r.raise_for_status()
            out: list[RemotePost] = []
            for p in r.json().get("data", []):
                ts = p.get("created_time")
                pub_dt = None
                if ts:
                    try:
                        pub_dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).replace(tzinfo=None)
                    except ValueError:
                        pub_dt = None
                out.append(
                    RemotePost(
                        external_post_id=p["id"],
                        body=p.get("message") or "",
                        published_at=pub_dt,
                        link=p.get("permalink_url"),
                        likes=p.get("reactions", {}).get("summary", {}).get("total_count", 0),
                        comments=p.get("comments", {}).get("summary", {}).get("total_count", 0),
                        shares=p.get("shares", {}).get("count", 0),
                    )
                )
            return out

