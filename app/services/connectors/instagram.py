"""
Instagram connector — uses the SAME Meta app as Facebook.

Requirements: an Instagram **Business** (or Creator) account linked to a
Facebook Page. Scopes: instagram_basic, instagram_content_publish,
pages_show_list, pages_read_engagement, business_management.

Publishing is two steps and REQUIRES media (Instagram has no text-only post):
  1. POST /{ig-user-id}/media        -> creation_id  (image_url or video_url)
  2. POST /{ig-user-id}/media_publish -> published id
The media URL must be publicly reachable by Meta's servers.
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


def _get_ig_creds():
    ig_cfg = get_platform_config("instagram")
    fb_cfg = get_platform_config("facebook")
    client_id = ig_cfg.get("client_id") or fb_cfg.get("client_id") or ""
    client_secret = ig_cfg.get("client_secret") or fb_cfg.get("client_secret") or ""
    redirect_uri = ig_cfg.get("redirect_uri") or ""
    return client_id, client_secret, redirect_uri


class InstagramConnector(BaseConnector):
    platform = "instagram"

    def authorize_url(
        self,
        state: str,
        code_challenge: str | None = None,
        redirect_uri: str | None = None,
        mode: str | None = None,
    ) -> str:
        client_id, _, default_redirect_uri = _get_ig_creds()
        params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri or default_redirect_uri,
            "state": state,
            "scope": (
                "instagram_basic,instagram_content_publish,instagram_manage_insights,"
                "pages_show_list,pages_read_engagement,business_management"
            ),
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
        client_id, client_secret, default_redirect_uri = _get_ig_creds()
        with httpx.Client(timeout=30) as c:
            r = c.get(f"{GRAPH}/oauth/access_token", params={
                "client_id": client_id,
                "client_secret": client_secret,
                "redirect_uri": redirect_uri or default_redirect_uri,
                "code": code,
            })
            r.raise_for_status()
            d = r.json()
        expires = None
        if "expires_in" in d:
            expires = datetime.now(timezone.utc) + timedelta(seconds=d["expires_in"])
        return TokenBundle(access_token=d["access_token"], expires_at=expires)

    def fetch_accounts(self, token: TokenBundle) -> list[RemoteAccount]:
        out: list[RemoteAccount] = []
        next_url: str | None = f"{GRAPH}/me/accounts"
        params: dict | None = {
            "access_token": token.access_token,
            "fields": "id,name,access_token,instagram_business_account",
            "limit": 100,
        }
        with httpx.Client(timeout=30) as c:
            while next_url:
                r = c.get(next_url, params=params)
                r.raise_for_status()
                body = r.json()
                for p in body.get("data", []):
                    iga = p.get("instagram_business_account")
                    if not iga:
                        continue
                    ig_id = iga["id"]
                    page_token = p.get("access_token", "")
                    detail_r = c.get(f"{GRAPH}/{ig_id}", params={
                        "access_token": page_token,
                        "fields": "username,profile_picture_url",
                    })
                    detail = detail_r.json() if detail_r.status_code == 200 else {}
                    out.append(RemoteAccount(
                        external_id=ig_id,
                        display_name=detail.get("username", p.get("name", "")),
                        avatar_url=detail.get("profile_picture_url", ""),
                        extra={"page_access_token": page_token},
                    ))
                next_url = body.get("paging", {}).get("next")
                params = None
        return out

    def publish(self, access_token, external_id, body, media, link) -> str:
        if not media:
            raise ValueError("Instagram requires at least one image or video")
        
        import time
        from urllib.parse import urlparse
        
        first = media[0]
        is_video = first.get("type") == "video"
        key = "video_url" if is_video else "image_url"
        
        # Instagram requires a public URL. If we are using localhost/relative URLs, 
        # replace them with the public base URL from the database-configured redirect URI.
        url = first["url"]
        parsed_url = urlparse(url)
        if parsed_url.hostname in ("localhost", "127.0.0.1") or not parsed_url.hostname:
            _, _, ig_redir = _get_ig_creds()
            if ig_redir:
                base_parsed = urlparse(ig_redir)
                base_url = f"{base_parsed.scheme}://{base_parsed.netloc}"
                url = base_url + parsed_url.path
        
        with httpx.Client(timeout=120) as c:
            # step 1: create container
            data = {
                "access_token": access_token,
                key: url,
                "caption": body,
            }
            if is_video:
                data["media_type"] = "REELS"
                
            cont = c.post(f"{GRAPH}/{external_id}/media", data=data)
            try:
                cont.raise_for_status()
            except httpx.HTTPStatusError as e:
                raise Exception(f"Instagram media create failed: {e.response.text}") from e
            creation_id = cont.json()["id"]

            # poll container status until it is FINISHED
            for _ in range(15):
                status_res = c.get(f"{GRAPH}/{creation_id}", params={
                    "access_token": access_token,
                    "fields": "status_code"
                })
                status_res.raise_for_status()
                status_code = status_res.json().get("status_code", "FINISHED")
                if status_code == "FINISHED":
                    break
                elif status_code == "ERROR":
                    raise Exception(f"Instagram media container failed with status {status_code}")
                time.sleep(5)

            # step 2: publish container
            pub = c.post(f"{GRAPH}/{external_id}/media_publish", data={
                "access_token": access_token,
                "creation_id": creation_id,
            })
            try:
                pub.raise_for_status()
            except httpx.HTTPStatusError as e:
                raise Exception(f"Instagram media publish failed: {e.response.text}") from e
            return pub.json()["id"]

    def fetch_metrics(self, access_token, external_id) -> MetricsBundle:
        with httpx.Client(timeout=30) as c:
            # Follower count
            r = c.get(f"{GRAPH}/{external_id}", params={
                "access_token": access_token,
                "fields": "followers_count,media_count",
            })
            r.raise_for_status()
            d = r.json()
            followers = d.get("followers_count", 0)

            # Total likes: sum like_count across up to 50 recent media
            total_likes = 0
            try:
                media_r = c.get(f"{GRAPH}/{external_id}/media", params={
                    "access_token": access_token,
                    "fields": "like_count",
                    "limit": 50,
                })
                media_r.raise_for_status()
                for item in media_r.json().get("data", []):
                    total_likes += item.get("like_count", 0)
            except Exception:
                pass  # like count is best-effort

        return MetricsBundle(followers=followers, likes=total_likes)

    def fetch_post_metrics(self, access_token: str, external_id: str, external_post_id: str) -> MetricsBundle | None:
        with httpx.Client(timeout=5) as c:
            r = c.get(f"{GRAPH}/{external_post_id}", params={
                "access_token": access_token,
                "fields": "like_count,comments_count",
            })
            r.raise_for_status()
            d = r.json()
            likes = d.get("like_count", 0)
            comments = d.get("comments_count", 0)

            impressions = 0
            try:
                for metric_pair in ("views,reach", "impressions,reach"):
                    ins = c.get(f"{GRAPH}/{external_post_id}/insights", params={
                        "access_token": access_token,
                        "metric": metric_pair,
                    })
                    if ins.status_code == 200:
                        for item in ins.json().get("data", []):
                            if item.get("name") in ("views", "impressions") and item.get("values"):
                                impressions = item["values"][0].get("value", 0)
                                break
                            if item.get("name") == "reach" and item.get("values") and not impressions:
                                impressions = item["values"][0].get("value", 0)
                        if impressions:
                            break
            except Exception:
                pass
            return MetricsBundle(likes=likes, comments=comments, impressions=impressions)

    def fetch_posts(self, access_token: str, external_id: str, limit: int = 25) -> list[RemotePost]:
        with httpx.Client(timeout=10) as c:
            r = c.get(
                f"{GRAPH}/{external_id}/media",
                params={
                    "access_token": access_token,
                    "fields": "id,caption,media_type,media_url,permalink,timestamp,like_count,comments_count",
                    "limit": limit,
                },
            )
            r.raise_for_status()
            out: list[RemotePost] = []
            for item in r.json().get("data", []):
                ts = item.get("timestamp")
                pub_dt = None
                if ts:
                    try:
                        pub_dt = datetime.fromisoformat(ts.replace("Z", "+00:00")).replace(tzinfo=None)
                    except ValueError:
                        pub_dt = None
                m_type = (item.get("media_type") or "").lower()
                media_url = item.get("media_url")
                out.append(
                    RemotePost(
                        external_post_id=item["id"],
                        body=item.get("caption") or "",
                        published_at=pub_dt,
                        link=item.get("permalink"),
                        media=[{"type": "video" if "video" in m_type else "image", "url": media_url}] if media_url else [],
                        likes=item.get("like_count", 0),
                        comments=item.get("comments_count", 0),
                    )
                )
            return out

