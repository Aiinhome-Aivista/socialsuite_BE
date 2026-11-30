"""
Unified LLM interface wrapper.
Delegates to the database-driven UnifiedLLMClient (`llm_manager.py`).
"""
from __future__ import annotations
from app.services.ai.llm_manager import llm_client, UnifiedLLMClient

# Alias mistral to the unified client so existing callers seamlessly use the active LLM from the DB
mistral = llm_client
