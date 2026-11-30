"""
Database-driven Unified LLM Manager supporting Google Gemini, OpenAI, Mistral, Groq, Anthropic, and Local LLMs.
No credentials are read from .env; all active configuration is fetched from the database `llm_connections` table.
"""
from __future__ import annotations

import json
import time
from typing import Optional, Tuple
import httpx
from sqlalchemy.orm import Session

from app.database import SessionLocal
from app.models.core import LLMConnection


def execute_llm_call(
    provider: str,
    model: str,
    api_key: Optional[str],
    base_url: Optional[str],
    system: str,
    user: str,
    temperature: float = 0.7,
    max_tokens: int = 800,
) -> str:
    """Executes a direct live API call to the specified LLM provider."""
    provider = (provider or "").strip().lower()
    model = (model or "").strip()
    api_key = (api_key or "").strip().strip("'\"")
    base_url = (base_url or "").strip().strip("'\"")

    timeout_seconds = 120.0 if provider == "local" else 45.0

    # 1. Google Gemini
    if provider == "gemini":
        if not api_key:
            raise ValueError("Gemini API key is required.")
        if not model:
            model = "gemini-1.5-flash"
        
        # Clean model name if user included 'models/' prefix
        clean_model = model.replace("models/", "")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{clean_model}:generateContent?key={api_key}"
        
        # Construct payload with system instructions
        combined_prompt = f"{system}\n\n{user}" if system else user
        payload = {
            "contents": [
                {
                    "parts": [{"text": combined_prompt}]
                }
            ],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": max_tokens,
            }
        }
        
        with httpx.Client(timeout=timeout_seconds) as client:
            resp = client.post(url, json=payload, headers={"Content-Type": "application/json"})
            if resp.status_code != 200:
                err_text = resp.text[:400]
                try:
                    err_json = resp.json()
                    err_text = err_json.get("error", {}).get("message", err_text)
                except Exception:
                    pass
                raise RuntimeError(f"Google Gemini API error ({resp.status_code}): {err_text}")
            
            data = resp.json()
            try:
                candidates = data.get("candidates", [])
                if not candidates:
                    raise RuntimeError("Gemini returned empty response candidates.")
                text_part = candidates[0]["content"]["parts"][0]["text"]
                return text_part.strip()
            except (KeyError, IndexError) as e:
                raise RuntimeError(f"Could not parse Gemini response: {e}")

    # 2. OpenAI
    elif provider == "openai":
        if not api_key:
            raise ValueError("OpenAI API key is required.")
        if not model:
            model = "gpt-4o-mini"
        
        url = "https://api.openai.com/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        with httpx.Client(timeout=timeout_seconds) as client:
            resp = client.post(url, json=payload, headers=headers)
            if resp.status_code != 200:
                err_text = resp.text[:400]
                try:
                    err_json = resp.json()
                    err_text = err_json.get("error", {}).get("message", err_text)
                except Exception:
                    pass
                raise RuntimeError(f"OpenAI error ({resp.status_code}): {err_text}")
            data = resp.json()
            return data["choices"][0]["message"]["content"].strip()

    # 3. Mistral AI
    elif provider == "mistral":
        if not api_key:
            raise ValueError("Mistral API key is required.")
        if not model:
            model = "mistral-small-latest"
        
        url = "https://api.mistral.ai/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        with httpx.Client(timeout=timeout_seconds) as client:
            resp = client.post(url, json=payload, headers=headers)
            if resp.status_code != 200:
                err_text = resp.text[:400]
                try:
                    err_json = resp.json()
                    err_text = err_json.get("message", err_text)
                except Exception:
                    pass
                raise RuntimeError(f"Mistral API error ({resp.status_code}): {err_text}")
            data = resp.json()
            return data["choices"][0]["message"]["content"].strip()

    # 4. Groq
    elif provider == "groq":
        if not api_key:
            raise ValueError("Groq API key is required.")
        if not model:
            model = "llama-3.3-70b-versatile"
        
        url = "https://api.groq.com/openai/v1/chat/completions"
        headers = {
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        with httpx.Client(timeout=timeout_seconds) as client:
            resp = client.post(url, json=payload, headers=headers)
            if resp.status_code != 200:
                err_text = resp.text[:400]
                try:
                    err_json = resp.json()
                    err_text = err_json.get("error", {}).get("message", err_text)
                except Exception:
                    pass
                raise RuntimeError(f"Groq API error ({resp.status_code}): {err_text}")
            data = resp.json()
            return data["choices"][0]["message"]["content"].strip()

    # 5. Anthropic Claude
    elif provider == "anthropic":
        if not api_key:
            raise ValueError("Anthropic API key is required.")
        if not model:
            model = "claude-3-5-haiku-20241022"
        
        url = "https://api.anthropic.com/v1/messages"
        headers = {
            "x-api-key": api_key,
            "anthropic-version": "2023-06-01",
            "Content-Type": "application/json",
        }
        payload = {
            "model": model,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        with httpx.Client(timeout=timeout_seconds) as client:
            resp = client.post(url, json=payload, headers=headers)
            if resp.status_code != 200:
                err_text = resp.text[:400]
                try:
                    err_json = resp.json()
                    err_text = err_json.get("error", {}).get("message", err_text)
                except Exception:
                    pass
                raise RuntimeError(f"Anthropic API error ({resp.status_code}): {err_text}")
            data = resp.json()
            return data["content"][0]["text"].strip()

    # 6. Local / Self-Hosted (Ollama / vLLM / LM Studio / OpenAI-compatible)
    elif provider == "local":
        if not base_url:
            raise ValueError("Base URL is required for Local LLM.")
        if not model:
            model = "mistral-small:24b"
        
        clean_url = base_url.rstrip("/")
        is_ollama_native = "api/generate" in clean_url
        
        if is_ollama_native:
            target_url = clean_url
            payload = {
                "model": model,
                "prompt": f"{system}\n\n{user}",
                "stream": False,
                "options": {
                    "temperature": temperature,
                    "num_predict": max_tokens,
                },
            }
        else:
            if clean_url.endswith("/v1"):
                target_url = clean_url + "/chat/completions"
            elif clean_url.endswith("/chat/completions"):
                target_url = clean_url
            else:
                target_url = clean_url + "/v1/chat/completions"
            
            payload = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": user},
                ],
                "temperature": temperature,
                "max_tokens": max_tokens,
            }
            
        with httpx.Client(timeout=timeout_seconds) as client:
            resp = client.post(target_url, json=payload)
            if resp.status_code != 200:
                raise RuntimeError(f"Local LLM Server returned HTTP {resp.status_code}: {resp.text[:300]}")
            data = resp.json()
            if is_ollama_native:
                return data.get("response", "").strip()
            else:
                return data["choices"][0]["message"]["content"].strip()

    else:
        raise ValueError(f"Unsupported LLM provider: {provider}")


class UnifiedLLMClient:
    """Singleton client that always looks up the actively connected LLM from DB."""

    def get_active_connection(self, db: Optional[Session] = None) -> LLMConnection:
        should_close = False
        if db is None:
            db = SessionLocal()
            should_close = True
        try:
            active_conn = db.query(LLMConnection).filter(LLMConnection.is_active == True).first()
            if not active_conn:
                raise RuntimeError(
                    "No active LLM connected. Please configure and connect an AI provider "
                    "(e.g. Google Gemini, OpenAI, Mistral, Groq, or Local LLM) from the Admin Panel."
                )
            return active_conn
        finally:
            if should_close:
                db.close()

    def chat(
        self,
        system: str,
        user: str,
        temperature: float = 0.7,
        max_tokens: int = 800,
        db: Optional[Session] = None,
    ) -> str:
        active_conn = self.get_active_connection(db)
        return execute_llm_call(
            provider=active_conn.provider,
            model=active_conn.model,
            api_key=active_conn.api_key,
            base_url=active_conn.base_url,
            system=system,
            user=user,
            temperature=temperature,
            max_tokens=max_tokens,
        )


llm_client = UnifiedLLMClient()
