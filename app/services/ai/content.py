"""Content generation use-cases (captions, hashtags, suggestions)."""
import json
from app.services.ai.mistral import mistral
from app.services.ai.vector_store import query_brand_context

PLATFORM_HINTS = {
    "x": "Keep it under 280 characters. Punchy, witty, and conversational. Use a strong hook.",
    "linkedin": "Professional and insightful tone. Use clear spacing. Start with a thought-provoking statement and end with a question to drive comments. No excessive emojis.",
    "instagram": "Warm, trendy, and highly visual. Start with a catchy hook. Use bullet points or spacing for readability. Always include emojis. End with a clear Call to Action (CTA).",
    "facebook": "Friendly, relatable, and community-oriented. Medium length. Encourage tags and shares.",
    "youtube": "Write a highly engaging and SEO-optimized video description. Include a hook, a summary, and clear calls to action (subscribe, like).",
    "pinterest": "Keyword-rich, inspirational, and aesthetic. Describe the visual clearly and include a CTA to save or click the link.",
}


def generate_caption(org_id: int, brief: str, platform: str, tone: str = "friendly") -> str:
    context = query_brand_context(org_id, brief, k=4)
    context_block = "\n".join(f"- {c}" for c in context) if context else "None on file."
    system = (
        "You are an elite, highly-paid social media copywriter and marketing strategist. "
        "Your goal is to write highly engaging, structured, and viral-worthy content. "
        "Match the brand voice from the provided context. "
        "Output ONLY the caption text. Do not include any introductory or concluding remarks."
    )
    user = (
        f"Brand voice / past examples:\n{context_block}\n\n"
        f"Platform: {platform}\n"
        f"Platform Rules: {PLATFORM_HINTS.get(platform, '')}\n"
        f"Desired tone: {tone}\n"
        f"Brief: {brief}\n\n"
        "Requirements:\n"
        "1. Start with an attention-grabbing hook.\n"
        "2. Keep the body structured and easy to read.\n"
        "3. End with a strong Call to Action (CTA).\n\n"
        "Write the caption now:"
    )
    return mistral.chat(system, user, temperature=0.7)


def generate_hashtags(brief: str, platform: str, count: int = 10) -> list[str]:
    system = (
        "You are an SEO and Social Media Hashtag Expert. "
        "Generate highly relevant, trendy, and searchable hashtags. "
        "Output ONLY a comma-separated list of hashtags. No extra text, no bullet points."
    )
    user = f"Topic: {brief}\nPlatform: {platform}\nGive exactly {count} highly effective hashtags. Mix broad and niche tags."
    raw = mistral.chat(system, user, temperature=0.6, max_tokens=200)
    tags = [t.strip().lstrip("#") for t in raw.replace("\n", ",").split(",")]
    return ["#" + t for t in tags if t][:count]


def generate_ideas(org_id: int, topic: str, n: int = 5) -> list[str]:
    context = query_brand_context(org_id, topic, k=3)
    ctx = "\n".join(f"- {c}" for c in context) if context else "None."
    system = "You are a content strategist. Output a numbered list of post ideas only."
    user = f"Brand context:\n{ctx}\n\nTopic: {topic}\nGive {n} distinct post ideas."
    raw = mistral.chat(system, user, temperature=0.9)
    ideas = [line.lstrip("0123456789.).- ").strip() for line in raw.splitlines() if line.strip()]
    return [i for i in ideas if i][:n]


def _pct_change(current: int, previous: int) -> float | None:
    if previous <= 0:
        return None
    return round(((current - previous) / previous) * 100.0, 1)


def _build_heuristic_suggestions(
    platform: str,
    display_name: str,
    account_metrics: dict,
    posts: list[dict],
    comparison: dict | None,
) -> dict:
    followers = account_metrics.get("followers", 0)
    impressions = account_metrics.get("impressions", 0)
    likes = account_metrics.get("likes", 0)

    if comparison and len(posts) >= 2:
        latest, prev = posts[0], posts[1]
        imp_delta = comparison["impressions_delta"]
        like_delta = comparison["likes_delta"]
        fol_delta = comparison["followers_delta"]
        imp_dir = "grew" if imp_delta >= 0 else "dropped"
        like_dir = "increased" if like_delta >= 0 else "decreased"
        overview = (
            f"Compared to the previous post on {display_name} ({platform}), your latest post's "
            f"impressions {imp_dir} by {abs(imp_delta):,} and likes {like_dir} by {abs(like_delta):,}"
            + (f" (followers {fol_delta:+,}). " if fol_delta != 0 else ". ")
            + (
                "Replicate the hook and format that drove higher reach, and pair it with a stronger call-to-action to convert views into followers and traffic."
                if imp_delta >= 0 and like_delta >= 0
                else "Focus the upcoming post on a sharper opening hook, richer visual media, and a clearer CTA to recover reach and engagement."
            )
        )
        has_link = latest.get("has_link", False)
        has_media = latest.get("has_media", False)
        body_len = len((latest.get("body") or "").strip())
    elif len(posts) == 1:
        latest = posts[0]
        overview = (
            f"Only 1 post is recorded for {display_name} ({platform}) so far "
            f"({latest.get('impressions', 0):,} impressions, {latest.get('likes', 0):,} likes). "
            "Publish a second post to unlock post-over-post comparison; in the meantime, optimize your next post using the targets below."
        )
        has_link = latest.get("has_link", False)
        has_media = latest.get("has_media", False)
        body_len = len((latest.get("body") or "").strip())
    else:
        overview = (
            f"No published posts are tracked yet for {display_name} ({platform}) "
            f"(account totals: {followers:,} followers, {impressions:,} impressions, {likes:,} likes). "
            "Use the recommendations below to structure your next post for maximum reach, engagement, and traffic."
        )
        has_link = False
        has_media = False
        body_len = 0

    checklist = []
    if not has_media:
        checklist.append("Attach a high-contrast image or short vertical video to boost feed dwell time.")
    else:
        checklist.append("Lead with your strongest visual frame in the first 2 seconds / first slide.")
    if not has_link:
        checklist.append("Include a clear destination link or bio-link CTA to capture referral traffic.")
    else:
        checklist.append("Move the value proposition before the link so users understand why to click.")
    if body_len < 60:
        checklist.append("Expand the caption with a 1-line hook, 2-3 key takeaways, and a question prompt.")
    else:
        checklist.append("Break long paragraphs into scannable lines with a bold opening hook.")
    checklist.append(f"Follow {platform.capitalize()} best practices: {PLATFORM_HINTS.get(platform, 'post consistently at peak audience hours.')}")

    return {
        "overview": overview,
        "comparison": comparison,
        "recommendations": {
            "followers": (
                f"End the next {platform.capitalize()} post with a reason to follow (e.g. a recurring series or part-2 teaser) "
                "and pin a top comment inviting new visitors to follow the account."
            ),
            "impressions": (
                "Open with a curiosity-driven hook in the first line, mix 3-5 niche + broad topic tags, "
                "and publish during your audience's highest-activity window."
            ),
            "likes": (
                "Pair relatable storytelling or a clear before/after takeaway with native media, "
                "and ask a low-friction question to spark early likes and replies."
            ),
            "traffic": (
                "Add a specific, benefit-led Call-to-Action (e.g. 'Read the full breakdown ->') "
                "with a trackable link or clear profile-link prompt to convert impressions into clicks."
            ),
        },
        "next_post_checklist": checklist,
        "generated_by": "heuristic",
    }


def generate_account_suggestions(
    org_id: int,
    platform: str,
    display_name: str,
    account_metrics: dict,
    posts: list[dict],
) -> dict:
    """Compare latest vs previous post and suggest improvements for the next post."""
    comparison = None
    if len(posts) >= 2:
        latest = posts[0]
        prev = posts[1]
        likes_delta = (latest.get("likes", 0) or 0) - (prev.get("likes", 0) or 0)
        imp_delta = (latest.get("impressions", 0) or 0) - (prev.get("impressions", 0) or 0)
        fol_delta = (latest.get("followers", 0) or 0) - (prev.get("followers", 0) or 0)
        score = likes_delta + imp_delta + fol_delta
        trend = "up" if score > 0 else ("down" if score < 0 else "flat")
        comparison = {
            "latest_post_id": latest.get("id"),
            "previous_post_id": prev.get("id"),
            "likes_delta": likes_delta,
            "impressions_delta": imp_delta,
            "followers_delta": fol_delta,
            "likes_pct": _pct_change(latest.get("likes", 0) or 0, prev.get("likes", 0) or 0),
            "impressions_pct": _pct_change(latest.get("impressions", 0) or 0, prev.get("impressions", 0) or 0),
            "trend": trend,
        }

    try:
        posts_summary = []
        for idx, p in enumerate(posts[:5]):
            label = "Latest post" if idx == 0 else ("Previous post" if idx == 1 else f"Post -{idx}")
            posts_summary.append(
                f"{label} (id={p.get('id')}, published={p.get('published_at')}, "
                f"impressions={p.get('impressions', 0)}, likes={p.get('likes', 0)}, "
                f"followers={p.get('followers', 0)}, has_media={p.get('has_media')}, has_link={p.get('has_link')}): "
                f"{(p.get('body') or '')[:220]}"
            )
        posts_text = "\n".join(posts_summary) if posts_summary else "No posts published yet."

        system = (
            "You are a senior social media growth strategist. Analyze the account's recent posts "
            "(especially comparing the latest post against the previous post) and return ONLY valid JSON "
            "with these exact keys: "
            '"overview" (string, 2-3 sentences comparing latest vs previous post), '
            '"recommendations" (object with keys "followers", "impressions", "likes", "traffic", each 1-2 actionable sentences for the next post), '
            '"next_post_checklist" (array of 3-4 concise action strings). '
            "Do not wrap in markdown or add extra keys."
        )
        user = (
            f"Account: {display_name} ({platform})\n"
            f"Platform rules: {PLATFORM_HINTS.get(platform, '')}\n"
            f"Account totals: followers={account_metrics.get('followers', 0)}, "
            f"impressions={account_metrics.get('impressions', 0)}, likes={account_metrics.get('likes', 0)}\n\n"
            f"Recent posts (newest first):\n{posts_text}"
        )
        raw = mistral.chat(system, user, temperature=0.5, max_tokens=400, timeout=12)
        cleaned = raw.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            if cleaned.lower().startswith("json"):
                cleaned = cleaned[4:].strip()
        parsed = json.loads(cleaned)
        recs = parsed.get("recommendations", {})
        return {
            "overview": str(parsed.get("overview", "")).strip(),
            "comparison": comparison,
            "recommendations": {
                "followers": str(recs.get("followers", "")).strip(),
                "impressions": str(recs.get("impressions", "")).strip(),
                "likes": str(recs.get("likes", "")).strip(),
                "traffic": str(recs.get("traffic", "")).strip(),
            },
            "next_post_checklist": [str(x) for x in parsed.get("next_post_checklist", [])[:5]],
            "generated_by": "ai",
        }
    except Exception:
        return _build_heuristic_suggestions(
            platform=platform,
            display_name=display_name,
            account_metrics=account_metrics,
            posts=posts,
            comparison=comparison,
        )
