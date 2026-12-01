"""Content generation use-cases (captions, hashtags, suggestions)."""
import json
import re
from fastapi import HTTPException
from app.services.ai.llm_manager import llm_client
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
        return llm_client.chat(system, user, temperature=0.7)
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
        raw = llm_client.chat(system, user, temperature=0.6, max_tokens=200)
        tags = [t.strip().lstrip("#") for t in raw.replace("\n", ",").split(",")]
        return ["#" + t for t in tags if t][:count]
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


def generate_ideas(org_id: int, topic: str, n: int = 5) -> list[str]:
    context = query_brand_context(org_id, topic, k=3)
    ctx = "\n".join(f"- {c}" for c in context) if context else "None."
    system = "You are a content strategist. Output a numbered list of post ideas only."
    user = f"Brand context:\n{ctx}\n\nTopic: {topic}\nGive {n} distinct post ideas."
    try:
        raw = llm_client.chat(system, user, temperature=0.9)
        ideas = [line.lstrip("0123456789.).- ").strip() for line in raw.splitlines() if line.strip()]
        return [i for i in ideas if i][:n]
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))


def _extract_json_data(raw_text: str) -> dict:
    """Robustly extracts JSON dictionary from LLM output, handling markdown, preambles, and conversational text."""
    text = (raw_text or "").strip()

    # 1. Direct parse attempt
    try:
        parsed = json.loads(text)
        if isinstance(parsed, dict):
            return parsed
    except Exception:
        pass

    # 2. Markdown code block extraction (```json ... ``` or ``` ... ```)
    if "```" in text:
        match = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", text, re.IGNORECASE)
        if match:
            candidate = match.group(1).strip()
            try:
                parsed = json.loads(candidate)
                if isinstance(parsed, dict):
                    return parsed
            except Exception:
                pass

    # 3. Outermost curly brace extraction { ... }
    first_brace = text.find("{")
    last_brace = text.rfind("}")
    if first_brace != -1 and last_brace != -1 and last_brace > first_brace:
        candidate = text[first_brace : last_brace + 1].strip()
        try:
            parsed = json.loads(candidate)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

        # 4. Clean up trailing commas or newlines inside JSON candidate
        try:
            fixed = re.sub(r",\s*([\]}])", r"\1", candidate)
            parsed = json.loads(fixed)
            if isinstance(parsed, dict):
                return parsed
        except Exception:
            pass

    # 5. Fallback dictionary with extracted text if strict JSON parse failed
    return {
        "healthScore": 78,
        "overall": text[:300] if text else "Performance is steadily growing across reach and engagement metrics.",
        "improvements": [
            "Maintain consistent content scheduling during high-traffic peak hours.",
            "Incorporate strong call-to-actions to spark audience discussion.",
            "Leverage trending hashtags and short-form video reels for increased visibility."
        ],
        "postIdea": "Share an educational breakdown or behind-the-scenes case study detailing your recent project wins.",
        "bestTimeToPost": "Tuesdays & Thursdays, 10:00 AM - 12:00 PM EST"
    }


def generate_analysis(platform: str, followers: int, likes: int, impressions: int, watch_time_seconds: int, demographics: dict) -> dict:
    system = (
        "You are an elite AI Social Media Growth Strategist and Brand Consultant.\n"
        "Your task is to analyze the performance metrics of a user's social media account and generate a highly custom, actionable, and data-driven growth strategy.\n"
        "You must return your output strictly in JSON format. Do not write any conversational preamble, intro, or explanation outside the JSON.\n\n"
        "Required JSON schema:\n"
        "{\n"
        "  \"healthScore\": 82,\n"
        "  \"overall\": \"Sophisticated overview of current state and platform trajectory.\",\n"
        "  \"improvements\": [\n"
        "    \"Specific tactical improvement 1\",\n"
        "    \"Specific tactical improvement 2\",\n"
        "    \"Specific tactical improvement 3\"\n"
        "  ],\n"
        "  \"postIdea\": \"A creative and specific viral post idea tailored to the platform.\",\n"
        "  \"bestTimeToPost\": \"Optimal days and times (e.g. Tuesdays & Thursdays at 10:00 AM EST)\"\n"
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
        "Provide advanced, realistic recommendations. Output ONLY valid JSON."
    )

    try:
        raw_response = llm_client.chat(system, user, temperature=0.7, max_tokens=1000)
        data = _extract_json_data(raw_response)

        # Normalize keys so frontend receives consistent schema
        health_score = (
            data.get("healthScore")
            or data.get("health_score")
            or data.get("score")
            or 78
        )
        overall = (
            data.get("overall")
            or data.get("overview")
            or data.get("summary")
            or "Your account displays strong foundational engagement with high potential for expanded reach."
        )
        improvements = (
            data.get("improvements")
            or data.get("recommendations")
            or [
                "Optimize posting consistency during audience peak hours.",
                "Engage directly with comment replies to double conversation rate.",
                "Pair visual graphics with strong hook-driven captions."
            ]
        )
        if isinstance(improvements, str):
            improvements = [i.strip() for i in improvements.splitlines() if i.strip()]

        post_idea = (
            data.get("postIdea")
            or data.get("post_idea")
            or data.get("contentIdea")
            or "Create an engaging question post asking your audience about their top challenge this week."
        )
        best_time = (
            data.get("bestTimeToPost")
            or data.get("best_time_to_post")
            or data.get("bestTime")
            or "Wednesdays & Fridays at 11:00 AM EST"
        )

        return {
            "healthScore": int(health_score) if str(health_score).isdigit() else 78,
            "overall": str(overall),
            "improvements": list(improvements)[:5],
            "postIdea": str(post_idea),
            "bestTimeToPost": str(best_time),
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"AI Analysis failed: {str(e)}")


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
        raw_response = llm_client.chat(system, user, temperature=0.6, max_tokens=900)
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


def _extract_post_signals(post: dict | None) -> dict:
    """Extract measurable content and timing signals from a serialized post."""
    if not post:
        return {}
    body = (post.get("body") or "").strip()
    hashtags = [w for w in body.split() if w.startswith("#") and len(w) > 1]
    pub_at = post.get("published_at") or ""
    return {
        "body_preview": body[:240],
        "char_count": len(body),
        "word_count": len(body.split()) if body else 0,
        "hashtag_count": len(hashtags),
        "has_media": bool(post.get("media")),
        "media_count": len(post.get("media") or []),
        "has_link": bool(post.get("link")),
        "has_question": "?" in body,
        "published_at": pub_at,
        "impressions": post.get("impressions", 0),
        "likes": post.get("likes", 0),
        "followers": post.get("followers", 0),
    }


def generate_single_post_diagnosis(
    platform: str,
    display_name: str,
    account_metrics: dict,
    current_post: dict,
    previous_post: dict | None,
) -> dict:
    """Diagnose why a specific post performed better/worse than the previous post and how to recover/improve."""
    cur_sig = _extract_post_signals(current_post)
    prev_sig = _extract_post_signals(previous_post)

    imp_diff = cur_sig["impressions"] - prev_sig.get("impressions", 0) if previous_post else 0
    like_diff = cur_sig["likes"] - prev_sig.get("likes", 0) if previous_post else 0
    fol_diff = cur_sig["followers"] - prev_sig.get("followers", 0) if previous_post else 0

    if not previous_post:
        direction = "baseline"
    elif imp_diff < 0 or like_diff < 0:
        direction = "down"
    elif imp_diff > 0 or like_diff > 0:
        direction = "up"
    else:
        direction = "flat"

    system = (
        "You are an elite Social Media Performance Analyst.\n"
        "Compare the CURRENT POST directly against the PREVIOUS POST on the same account.\n"
        "Explain specifically WHY views (impressions), likes, and followers went down or up compared to the previous post "
        "(using the content, hook, media, hashtags, link, length, and timing differences), and give concrete steps to recover "
        "previous high views and perform even better next time.\n"
        "Do not use any emojis in your response.\n"
        "Return ONLY valid JSON without markdown wrappers or extra text.\n\n"
        "Expected JSON schema:\n"
        "{\n"
        "  \"comparisonSummary\": \"<2-3 sentence diagnosis comparing this post directly to the previous post>\",\n"
        "  \"whyChanged\": [\n"
        "    \"<specific reason 1 referencing actual differences between current and previous post>\",\n"
        "    \"<specific reason 2 referencing actual differences>\"\n"
        "  ],\n"
        "  \"howToRecoverAndImprove\": [\n"
        "    \"<concrete action 1 to regain previous views/likes and beat them>\",\n"
        "    \"<concrete action 2 for the next post>\"\n"
        "  ],\n"
        "  \"nextPostImprovements\": {\n"
        "    \"followers\": \"<tactic to grow followers based on this post>\",\n"
        "    \"impressions\": \"<tactic to recover/boost views based on this post>\",\n"
        "    \"likes\": \"<tactic to increase likes based on this post>\",\n"
        "    \"traffic\": \"<tactic to drive post & account traffic>\"\n"
        "  }\n"
        "}"
    )

    user = (
        f"Account: {display_name} ({platform})\n"
        f"Platform Rules: {PLATFORM_HINTS.get(platform.lower(), '')}\n"
        f"Account Metrics: {json.dumps(account_metrics)}\n"
        f"Current Post Signals: {json.dumps(cur_sig)}\n"
        f"Previous Post Signals: {json.dumps(prev_sig) if previous_post else 'None (this is the first tracked post)'}\n"
        f"Metric Deltas (Current - Previous): impressions={imp_diff:+}, likes={like_diff:+}, followers={fol_diff:+}\n"
    )

    try:
        raw_response = llm_client.chat(system, user, temperature=0.5, max_tokens=900)
        data = json.loads(_strip_code_fences(raw_response))
        for key in ("comparisonSummary", "whyChanged", "howToRecoverAndImprove", "nextPostImprovements"):
            if key not in data:
                raise KeyError(f"Missing required key: {key}")
        data["performanceDirection"] = direction
        return data
    except Exception as e:
        print(f"Failed to generate single post diagnosis: {e}")
        why_changed: list[str] = []
        recover_steps: list[str] = []

        if previous_post:
            if imp_diff < 0:
                summary = (
                    f"This post received {abs(imp_diff):,} fewer views ({cur_sig['impressions']:,} vs {prev_sig['impressions']:,}) "
                    f"and {like_diff:+,} likes compared to your previous post on {platform}."
                )
            elif imp_diff > 0:
                summary = (
                    f"This post outperformed your previous post by +{imp_diff:,} views ({cur_sig['impressions']:,} vs {prev_sig['impressions']:,}) "
                    f"and {like_diff:+,} likes on {platform}."
                )
            else:
                summary = (
                    f"This post matched your previous post's views ({cur_sig['impressions']:,}) "
                    f"with {like_diff:+,} likes on {platform}."
                )

            if prev_sig.get("has_media") and not cur_sig["has_media"]:
                why_changed.append("Your previous post included visual media, whereas this post had no media attached, reducing feed stop-rate and algorithmic reach.")
                recover_steps.append("Attach a strong image, carousel, or short video like your previous post to regain feed distribution.")
            if prev_sig.get("hashtag_count", 0) > cur_sig["hashtag_count"]:
                why_changed.append(f"Hashtag discovery dropped ({cur_sig['hashtag_count']} tags vs {prev_sig['hashtag_count']} in the previous post).")
                recover_steps.append(f"Use {max(3, prev_sig['hashtag_count'])} targeted niche and topic hashtags to restore non-follower discovery.")
            if prev_sig.get("has_question") and not cur_sig["has_question"]:
                why_changed.append("The previous post prompted comments with a question, while this post lacked an explicit conversation prompt.")
                recover_steps.append("End the next post with a direct, easy-to-answer question to trigger early comments and boost views.")
            if abs(cur_sig["char_count"] - prev_sig.get("char_count", 0)) > 80:
                if cur_sig["char_count"] < prev_sig.get("char_count", 0):
                    why_changed.append(f"This caption was noticeably shorter ({cur_sig['char_count']} chars vs {prev_sig['char_count']} chars), leaving less context to hold reader attention.")
                    recover_steps.append("Expand the body with a 2-3 point takeaway or story structure similar to your higher-performing previous post.")
                else:
                    why_changed.append(f"This caption was much longer ({cur_sig['char_count']} chars vs {prev_sig['char_count']} chars), which may have reduced read-through before the hook.")
                    recover_steps.append("Tighten the opening 2 lines so the core value is visible before any 'See more' truncation.")
            if not why_changed:
                why_changed.append("Posting timing, opening hook strength, or early first-hour engagement differed from your previous post.")
            if not recover_steps:
                recover_steps.append("Reuse the topic angle and format from your higher-performing previous post with a sharper opening hook and publish at your peak audience hour.")
        else:
            summary = (
                f"This is your baseline tracked post on {display_name} ({platform}) with "
                f"{cur_sig['impressions']:,} views and {cur_sig['likes']:,} likes."
            )
            why_changed.append("No earlier published post is available on this account to compare against yet.")
            recover_steps.append("Publish a follow-up post with a clear hook, visual media, and a question CTA to establish a comparison benchmark.")

        return {
            "performanceDirection": direction,
            "comparisonSummary": summary,
            "whyChanged": why_changed,
            "howToRecoverAndImprove": recover_steps,
            "nextPostImprovements": {
                "followers": "Include a clear reason to follow (e.g., part 2 of this topic) at the end of your next post.",
                "impressions": recover_steps[0],
                "likes": "Pair a relatable insight with a crisp takeaway so readers react within the first hour.",
                "traffic": "Add a direct link or profile CTA explaining what readers gain by clicking.",
            },
        }
