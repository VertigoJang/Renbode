# SPDX-License-Identifier: AGPL-3.0-only
"""Minimal client for any OpenAI-compatible chat endpoint.

Examples of RENBODE_LLM_BASE_URL:
  Gemini      https://generativelanguage.googleapis.com/v1beta/openai
  OpenRouter  https://openrouter.ai/api/v1
  Ollama      http://localhost:11434/v1
The model name changes often, so it is always read from the environment:
RENBODE_LLM_MODEL (all tasks), or RENBODE_LLM_MODEL_CLASSIFY / _BRIEFING per task.
"""
from __future__ import annotations

import http.client
import json
import re
import time
import urllib.error
import urllib.request

from .config import USER_AGENT, Settings

_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


class LLMError(RuntimeError):
    pass


def chat(settings: Settings, system: str, user: str, retries: int = 3, model: str | None = None,
         temperature: float = 0.2, timeout: int = 120) -> str:
    body = json.dumps(
        {
            "model": model or settings.llm_model,
            "temperature": temperature,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
    ).encode("utf-8")
    url = settings.llm_base_url.rstrip("/") + "/chat/completions"
    last = "no attempt"
    for attempt in range(retries):
        req = urllib.request.Request(
            url,
            data=body,
            headers={
                "Authorization": f"Bearer {settings.llm_api_key}",
                "Content-Type": "application/json",
                "User-Agent": USER_AGENT,
            },
        )
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
                data = json.loads(resp.read())
            choice = data["choices"][0]
            content = (choice.get("message") or {}).get("content")
            if not isinstance(content, str) or not content.strip():
                # A provider may answer without any text (its content filter, or an empty reply).
                raise ValueError(f"empty answer (finish_reason {choice.get('finish_reason')!r})")
            return content
        except urllib.error.HTTPError as exc:
            # The provider's own words say why (busy, quota, unknown model). Never contains the key.
            try:
                detail = " ".join(exc.read(600).decode("utf-8", "replace").split())[:240]
            except OSError:
                detail = ""
            last = f"HTTP {exc.code}" + (f" {detail}" if detail else "")
            if exc.code not in (429, 500, 502, 503):
                break
        except (urllib.error.URLError, http.client.HTTPException, KeyError, IndexError, ValueError, TypeError, AttributeError, TimeoutError, ConnectionError) as exc:
            last = f"{type(exc).__name__}: {exc}"
        if attempt + 1 < retries:
            time.sleep(5 * (attempt + 1))  # free tiers rate-limit: back off instead of hammering
    raise LLMError(last)


def chat_json(settings: Settings, system: str, user: str, model: str | None = None, temperature: float = 0.2,
              retries: int = 3, timeout: int = 120) -> dict:
    text = _FENCE.sub("", chat(settings, system, user, retries=retries, model=model, temperature=temperature, timeout=timeout).strip())
    try:
        return json.loads(text)
    except ValueError as exc:
        raise LLMError(f"model did not return JSON: {exc}") from exc
