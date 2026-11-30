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
    try:
        return mistral.chat(system, user, temperature=0.7)
    except Exception as e:
        print(f"Failed to generate caption with AI: {e}")
        platform_lower = platform.lower() if platform else ""
        if platform_lower == "x":
            return f"Looking to elevate your approach? Here's the key: {brief}. Focus on what drives real impact. #growth"
        elif platform_lower == "linkedin":
            return (
                f"Unlocking success with {brief} is all about strategy and execution.\n\n"
                "Here are three things to keep in mind:\n"
                "1. Clarity over complexity\n"
                "2. Focus on consistency\n"
                "3. Drive engagement through real discussions\n\n"
                "What are your thoughts on this? Let's discuss in the comments below!"
            )
        elif platform_lower == "instagram":
            return (
                f"Ready to scale? Let's talk about: {brief}!\n\n"
                "Every post is an opportunity to connect and grow. Keep creating, keep experimenting, and stay authentic.\n\n"
                "Save this for later and tag a creator who needs to see this!"
            )
        elif platform_lower == "facebook":
            return (
                f"Let's dive into {brief} today! Community is at the heart of everything we do, and sharing these experiences helps us grow together.\n\n"
                "How do you handle this in your workspace? Share this post with your team!"
            )
        elif platform_lower == "youtube":
            return (
                f"In this video, we cover everything you need to know about {brief}.\n\n"
                "We break down practical strategies, workflows, and tools to help you succeed.\n\n"
                "Subscribe for more weekly updates, and hit the like button if this helps!"
            )
        else:
            return f"Exploring {brief}. The best way to make progress is to start today! What is your biggest takeaway?"


def generate_hashtags(brief: str, platform: str, count: int = 10) -> list[str]:
    system = (
        "You are an SEO and Social Media Hashtag Expert. "
        "Generate highly relevant, trendy, and searchable hashtags. "
        "Output ONLY a comma-separated list of hashtags. No extra text, no bullet points."
    )
    user = f"Topic: {brief}\nPlatform: {platform}\nGive exactly {count} highly effective hashtags. Mix broad and niche tags."
    try:
        raw = mistral.chat(system, user, temperature=0.6, max_tokens=200)
        tags = [t.strip().lstrip("#") for t in raw.replace("\n", ",").split(",")]
        return ["#" + t for t in tags if t][:count]
    except Exception as e:
        print(f"Failed to generate hashtags with AI: {e}")
        words = [w.strip(".,!?;:()#").lower() for w in brief.split() if len(w) > 3] if brief else []
        words = [w for w in words if w.isalnum()]
        fallback_tags = words + ["socialmedia", "strategy", "growth", "marketing", platform.lower() if platform else "social"]
        seen = set()
        unique_tags = []
        for t in fallback_tags:
            if t not in seen:
                seen.add(t)
                unique_tags.append("#" + t)
        return unique_tags[:count]


def generate_ideas(org_id: int, topic: str, n: int = 5) -> list[str]:
    context = query_brand_context(org_id, topic, k=3)
    ctx = "\n".join(f"- {c}" for c in context) if context else "None."
    system = "You are a content strategist. Output a numbered list of post ideas only."
    user = f"Brand context:\n{ctx}\n\nTopic: {topic}\nGive {n} distinct post ideas."
    try:
        raw = mistral.chat(system, user, temperature=0.9)
        ideas = [line.lstrip("0123456789.).- ").strip() for line in raw.splitlines() if line.strip()]
        return [i for i in ideas if i][:n]
    except Exception as e:
        print(f"Failed to generate ideas with AI: {e}")
        return [
            f"Introduction to {topic or 'your topic'}: Key concepts & basic definitions.",
            f"Top 5 common mistakes to avoid when working with {topic or 'your topic'}.",
            f"A deep dive case study showcasing real-world results of {topic or 'your topic'}.",
            f"How to optimize your workflow when managing {topic or 'your topic'}.",
            f"The future of {topic or 'your topic'}: Trends and predictions to watch."
        ][:n]


def generate_analysis(platform: str, followers: int, likes: int, impressions: int, watch_time_seconds: int, demographics: dict) -> dict:
    system = (
        "You are an elite AI Social Media Growth Strategist and Brand Consultant.\n"
        "Your task is to analyze the performance metrics of a user's social media account and generate a highly custom, actionable, and data-driven growth strategy.\n"
        "You must return your output strictly in JSON format. Do not write any markdown wrappers (like ```json), introduction, or explanations outside the JSON structure.\n\n"
        "Expected JSON schema:\n"
        "{\n"
        "  \"healthScore\": <integer between 0 and 100 based on the metrics relative to typical performance metrics>,\n"
        "  \"overall\": \"<a 2-3 sentence sophisticated and analytical overview of their current growth state, platform presence, and core strategy>\",\n"
        "  \"improvements\": [\n"
        "    \"<actionable improvement point 1 with specific metrics/tactics>\",\n"
        "    \"<actionable improvement point 2 with specific metrics/tactics>\",\n"
        "    \"<actionable improvement point 3 with specific metrics/tactics>\"\n"
        "  ],\n"
        "  \"postIdea\": \"<a detailed, highly creative, and specific viral-worthy content idea for their next post, tailored to the platform>\",\n"
        "  \"bestTimeToPost\": \"<specific days and times, e.g. 'Tuesdays & Thursdays, 9:00 AM - 11:00 AM EST', optimized for this platform's audience>\"\n"
        "}"
    )

    user = (
        f"Please analyze the growth metrics for this account:\n"
        f"- Platform: {platform}\n"
        f"- Followers: {followers:,}\n"
        f"- Engagement (Likes/Interactions): {likes:,}\n"
        f"- Impressions/Reach: {impressions:,}\n"
        f"- Watch Time (seconds): {watch_time_seconds:,}\n"
        f"- Demographics Data: {json.dumps(demographics) if demographics else 'None'}\n\n"
        "Platform-specific context:\n"
        "Provide advanced, realistic recommendations. Avoid generic advice like 'post high quality content' or 'use hashtags'. Be highly specific, tactical, and copywriter-grade."
    )

    try:
        raw_response = mistral.chat(system, user, temperature=0.7, max_tokens=1000)

        # Remove code block formatting if present
        cleaned = raw_response.strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            if len(lines) > 2:
                cleaned = "\n".join(lines[1:-1])
            if cleaned.startswith("json"):
                cleaned = cleaned[4:].strip()

        data = json.loads(cleaned)
        # Validate structure
        required_keys = ["healthScore", "overall", "improvements", "postIdea", "bestTimeToPost"]
        for key in required_keys:
            if key not in data:
                raise KeyError(f"Missing required key: {key}")
        return data
    except Exception as e:
        print(f"Failed to generate or parse AI Analysis: {e}")
        # Generate simple fallback structured response
        return {
            "healthScore": 75,
            "overall": "The metrics show solid foundational engagement, but there is room for improvement in overall reach and consistent formatting across posts.",
            "improvements": [
                "Focus on platform-specific video formats (e.g. Reels/Shorts) to expand reach.",
                "Engage directly with community comments within the first hour of posting.",
                "Refine posting schedule based on active hours of your demographics."
            ],
            "postIdea": f"Create an interactive post sharing a key learning or industry insight that prompts user comments.",
            "bestTimeToPost": "Wednesdays at 11:30 AM EST"
        }


def _strip_code_fences(raw: str) -> str:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if len(lines) > 2:
            cleaned = "\n".join(lines[1:-1])
        if cleaned.startswith("json"):
            cleaned = cleaned[4:].strip()
    return cleaned


def generate_post_comparison_suggestions(
    platform: str,
    display_name: str,
    account_metrics: dict,
    posts: list[dict],
) -> dict:
    """Compare recent posts with previous ones and suggest improvements for the next post."""
    latest = posts[0] if len(posts) >= 1 else None
    previous = posts[1] if len(posts) >= 2 else None
    recent_slice = posts[:5]

    system = (
        "You are an elite Social Media Growth Strategist.\n"
        "Compare the account's latest post against its previous post(s) and overall account performance.\n"
        "Provide concrete, actionable recommendations for the NEXT / UPCOMING post to improve followers, impressions, likes, and traffic to both the post and the account.\n"
        "Do not use any emojis in your response.\n"
        "Return ONLY valid JSON without markdown wrappers or extra text.\n\n"
        "Expected JSON schema:\n"
        "{\n"
        "  \"comparisonSummary\": \"<2-3 sentence comparison of the latest post vs previous post(s) and account baseline>\",\n"
        "  \"metricTrends\": {\n"
        "    \"followers\": \"<1 sentence trend comparing latest vs previous post>\",\n"
        "    \"impressions\": \"<1 sentence trend comparing latest vs previous post>\",\n"
        "    \"likes\": \"<1 sentence trend comparing latest vs previous post>\",\n"
        "    \"traffic\": \"<1 sentence assessment of traffic/link/CTA strength vs previous post>\"\n"
        "  },\n"
        "  \"nextPostImprovements\": {\n"
        "    \"followers\": \"<specific tactic for next post to grow account followers>\",\n"
        "    \"impressions\": \"<specific tactic for next post to boost reach/impressions>\",\n"
        "    \"likes\": \"<specific tactic for next post to increase likes/engagement>\",\n"
        "    \"traffic\": \"<specific tactic for next post to drive profile & link traffic>\"\n"
        "  },\n"
        "  \"upcomingPostIdea\": \"<concrete hook + format + CTA idea for the upcoming post>\"\n"
        "}"
    )

    posts_summary = [
        {
            "position": "latest" if idx == 0 else f"previous_{idx}",
            "published_at": p.get("published_at"),
            "body_preview": (p.get("body") or "")[:220],
            "has_media": bool(p.get("media")),
            "has_link": bool(p.get("link")),
            "followers": p.get("followers", 0),
            "impressions": p.get("impressions", 0),
            "likes": p.get("likes", 0),
        }
        for idx, p in enumerate(recent_slice)
    ]

    user = (
        f"Account: {display_name} ({platform})\n"
        f"Platform Rules: {PLATFORM_HINTS.get(platform.lower(), '')}\n"
        f"Account Totals: {json.dumps(account_metrics)}\n"
        f"Recent Posts (newest first): {json.dumps(posts_summary)}\n\n"
        "Analyze what changed between the previous post and the latest post, and tell the creator exactly what to improve in the upcoming post."
    )

    try:
        raw_response = mistral.chat(system, user, temperature=0.6, max_tokens=900)
        data = json.loads(_strip_code_fences(raw_response))
        for key in ("comparisonSummary", "metricTrends", "nextPostImprovements", "upcomingPostIdea"):
            if key not in data:
                raise KeyError(f"Missing required key: {key}")
        return data
    except Exception as e:
        print(f"Failed to generate post comparison suggestions: {e}")
        if latest and previous:
            imp_diff = latest.get("impressions", 0) - previous.get("impressions", 0)
            like_diff = latest.get("likes", 0) - previous.get("likes", 0)
            fol_diff = latest.get("followers", 0) - previous.get("followers", 0)
            summary = (
                f"Compared to your previous post on {platform}, your latest post saw "
                f"{imp_diff:+,} impressions, {like_diff:+,} likes, and {fol_diff:+,} followers."
            )
            imp_trend = f"Impressions moved by {imp_diff:+,} ({latest.get('impressions', 0):,} vs {previous.get('impressions', 0):,})."
            like_trend = f"Likes moved by {like_diff:+,} ({latest.get('likes', 0):,} vs {previous.get('likes', 0):,})."
            fol_trend = f"Follower count shifted by {fol_diff:+,} ({latest.get('followers', 0):,} vs {previous.get('followers', 0):,})."
        elif latest:
            summary = (
                f"Only one published post is tracked on {display_name} ({platform}) so far "
                f"({latest.get('impressions', 0):,} impressions, {latest.get('likes', 0):,} likes). "
                "Use it as your baseline to optimize the next post."
            )
            imp_trend = f"Baseline impressions: {latest.get('impressions', 0):,}."
            like_trend = f"Baseline likes: {latest.get('likes', 0):,}."
            fol_trend = f"Current account followers: {account_metrics.get('followers', 0):,}."
        else:
            summary = (
                f"No published posts are recorded yet for {display_name} ({platform}). "
                "Publishing your first tracked post will unlock post-over-post comparison."
            )
            imp_trend = "No post impressions recorded yet."
            like_trend = "No post likes recorded yet."
            fol_trend = f"Current account followers: {account_metrics.get('followers', 0):,}."

        has_link = bool(latest and latest.get("link"))
        traffic_trend = (
            "Your latest post included a direct link to capture outbound traffic."
            if has_link
            else "Your latest post did not include a link, limiting measurable click-through traffic."
        )

        return {
            "comparisonSummary": summary,
            "metricTrends": {
                "followers": fol_trend,
                "impressions": imp_trend,
                "likes": like_trend,
                "traffic": traffic_trend,
            },
            "nextPostImprovements": {
                "followers": f"End your next {platform} post with a clear reason to follow (e.g. a multi-part series or recurring weekly insight) and pin a concise value proposition.",
                "impressions": f"Open with a stronger pattern-interrupt hook in the first 2 lines and pair with native visual media to boost {platform} algorithmic distribution.",
                "likes": "Ask a low-friction question or share a crisp, saveable takeaway so readers react and engage within the first hour.",
                "traffic": "Include a dedicated call-to-action directing readers to your link or profile bio, and preview the exact benefit they get by clicking.",
            },
            "upcomingPostIdea": f"Share a 3-point breakdown of a key win or lesson for your {platform} audience, attach a clean visual, and end with a direct link + question CTA.",
        }
