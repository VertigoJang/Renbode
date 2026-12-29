# SPDX-License-Identifier: AGPL-3.0-only
"""Settings shared by every pipeline stage. All secrets come from the environment."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent
DATA_DIR = PACKAGE_DIR.parent / "data"

# Order shown in the app. Keys are the codes used in file names and JSON.
LANGUAGES: dict[str, dict[str, str]] = {
    "en": {"name": "English", "bcp47": "en-US"},
    "ko": {"name": "한국어", "bcp47": "ko-KR"},
    "de": {"name": "Deutsch", "bcp47": "de-DE"},
    "ja": {"name": "日本語", "bcp47": "ja-JP"},
    "fr": {"name": "Français", "bcp47": "fr-FR"},
    "zh": {"name": "中文", "bcp47": "zh-CN"},
    "ru": {"name": "Русский", "bcp47": "ru-RU"},
    "es": {"name": "Español", "bcp47": "es-ES"},
    "pt": {"name": "Português", "bcp47": "pt-BR"},
    "ar": {"name": "العربية", "bcp47": "ar-SA"},
}

USER_AGENT = "Renbode/0.1 (+https://github.com/VertigoJang/Renbode)"


@dataclass
class Settings:
    out_dir: Path
    feeds_file: Path = DATA_DIR / "feeds.json"
    conflicts_file: Path = DATA_DIR / "conflicts.json"
    countries_file: Path = DATA_DIR / "countries.json"
    tts_file: Path = DATA_DIR / "tts.json"
    # Any OpenAI-compatible chat endpoint (Gemini, OpenRouter, Groq, Ollama ...).
    llm_base_url: str = field(default_factory=lambda: os.environ.get("RENBODE_LLM_BASE_URL", ""))
    llm_api_key: str = field(default_factory=lambda: os.environ.get("RENBODE_LLM_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: os.environ.get("RENBODE_LLM_MODEL", ""))
    # Optional per-task models. Limits are counted per model, so a light model for labelling and a
    # stronger one for writing keeps one task from using up the other's allowance.
    llm_model_classify: str = field(default_factory=lambda: os.environ.get("RENBODE_LLM_MODEL_CLASSIFY", ""))
    llm_model_briefing: str = field(default_factory=lambda: os.environ.get("RENBODE_LLM_MODEL_BRIEFING", ""))
    # Working files that are not served to the web (feed cache, counters, briefing requests).
    state_dir: Path | None = None
    # A new high-priority story may trigger an extra briefing, but not more often than this.
    breaking_cooldown_minutes: int = 30
    # Hard stop for AI use per day (one briefing = 10 AI calls: 1 write + 9 translations).
    max_briefings_per_day: int = field(default_factory=lambda: int(os.environ.get("RENBODE_MAX_BRIEFINGS_PER_DAY", "12")))
    # Hard stop for classification calls per day (one call labels up to 40 new headlines).
    max_classify_calls_per_day: int = field(default_factory=lambda: int(os.environ.get("RENBODE_MAX_CLASSIFY_CALLS_PER_DAY", "300")))
    story_window_hours: int = 48
    alert_window_hours: int = 6
    max_stories: int = 300
    http_timeout: int = 20
    sample: bool = False  # True only for the built-in placeholder data

    @property
    def llm_enabled(self) -> bool:
        return bool(self.llm_base_url and self.llm_api_key and (self.llm_model or self.llm_model_classify or self.llm_model_briefing))

    def model_for(self, task: str) -> str:
        """task is "classify" or "briefing". Falls back to the general model, then to the other task's."""
        own, other = (self.llm_model_classify, self.llm_model_briefing) if task == "classify" else (self.llm_model_briefing, self.llm_model_classify)
        return own or self.llm_model or other
