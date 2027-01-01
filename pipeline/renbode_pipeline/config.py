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


def _tts_file() -> Path:
    named = os.environ.get("RENBODE_TTS_FILE")
    if named:
        return Path(named)
    local = Path("/etc/renbode/tts.json")
    return local if local.is_file() else DATA_DIR / "tts.json"


def _social_file() -> Path:
    """A server may keep its own list of accounts in /etc/renbode/social.json."""
    named = os.environ.get("RENBODE_SOCIAL_FILE")
    if named:
        return Path(named)
    local = Path("/etc/renbode/social.json")
    return local if local.is_file() else DATA_DIR / "social.json"


@dataclass
class Settings:
    out_dir: Path
    feeds_file: Path = DATA_DIR / "feeds.json"
    conflicts_file: Path = DATA_DIR / "conflicts.json"
    countries_file: Path = DATA_DIR / "countries.json"
    # Speech engines. A server keeps its own list in /etc/renbode/tts.json; the file in the
    # repository names none.
    tts_file: Path = field(default_factory=lambda: _tts_file())
    # Free keys for market figures (markets.py). Without a key that source is left out.
    fred_key: str = field(default_factory=lambda: os.environ.get("RENBODE_FRED_KEY", ""))
    eia_key: str = field(default_factory=lambda: os.environ.get("RENBODE_EIA_KEY", ""))
    ecos_key: str = field(default_factory=lambda: os.environ.get("RENBODE_ECOS_KEY", ""))
    # Bluesky accounts read beside the feeds (see social.py). An empty list reads none.
    social_file: Path = field(default_factory=lambda: _social_file())
    social_time_budget_seconds: float = 40
    # The accounts are asked this often, not at every news run: nearly every run would otherwise
    # bring one new post and with it one more labelling call (a daily allowance of 400 calls is
    # used up by the feeds and the posts together). With a paid key this can go down to 3.
    social_every_minutes: float = field(default_factory=lambda: float(os.environ.get("RENBODE_SOCIAL_EVERY", "9")))
    # What only observers (reporters, analysts) say is shown as unverified, and only from this
    # support score on: one observer of the first rank, or two independent ones (credibility.py).
    unverified_min_score: int = 40
    # Any OpenAI-compatible chat endpoint (Gemini, OpenRouter, Groq, Ollama ...).
    llm_base_url: str = field(default_factory=lambda: os.environ.get("RENBODE_LLM_BASE_URL", ""))
    llm_api_key: str = field(default_factory=lambda: os.environ.get("RENBODE_LLM_API_KEY", ""))
    llm_model: str = field(default_factory=lambda: os.environ.get("RENBODE_LLM_MODEL", ""))
    # Optional per-task models. Limits are counted per model, so a light model for labelling and a
    # stronger one for writing keeps one task from using up the other's allowance.
    llm_model_classify: str = field(default_factory=lambda: os.environ.get("RENBODE_LLM_MODEL_CLASSIFY", ""))
    llm_model_briefing: str = field(default_factory=lambda: os.environ.get("RENBODE_LLM_MODEL_BRIEFING", ""))
    # Translating the finished briefing takes 9 of its 10 calls. A separate model here lets a
    # small daily allowance on the writing model go to writing only. Empty = the briefing model.
    llm_model_translate: str = field(default_factory=lambda: os.environ.get("RENBODE_LLM_MODEL_TRANSLATE", ""))
    # Working files that are not served to the web (feed cache, counters, briefing requests).
    state_dir: Path | None = None
    # A new high-priority story may trigger an extra briefing, but not more often than this.
    breaking_cooldown_minutes: int = 30
    # Hard stop for AI use per day (one briefing = 1 writing call + 9 translation calls).
    max_briefings_per_day: int = field(default_factory=lambda: int(os.environ.get("RENBODE_MAX_BRIEFINGS_PER_DAY", "12")))
    # Hard stop for classification calls per day (one call labels up to 40 new headlines).
    # A run every 3 minutes makes at most 480 calls a day when every run finds something new;
    # 400 stays under a 500-a-day allowance with room for retries.
    max_classify_calls_per_day: int = field(default_factory=lambda: int(os.environ.get("RENBODE_MAX_CLASSIFY_CALLS_PER_DAY", "400")))
    # Seconds to wait between labelling calls of one run. Only a first run sends several calls
    # in a row; a model with a small per-minute allowance needs the pause then.
    classify_pause_seconds: float = field(default_factory=lambda: float(os.environ.get("RENBODE_CLASSIFY_PAUSE", "0")))
    # Labelling must not hold up the news run: one call may take this long at most, and when the
    # whole run has spent the budget the remaining headlines wait for the next run.
    classify_call_timeout: int = 45
    classify_time_budget_seconds: float = field(default_factory=lambda: float(os.environ.get("RENBODE_CLASSIFY_TIME_BUDGET", "150")))
    # Headlines in the other nine languages: one call translates up to 8 new headlines. The
    # translation model is shared with the briefing (9 calls per briefing), so this has its own cap.
    max_title_calls_per_day: int = field(default_factory=lambda: int(os.environ.get("RENBODE_MAX_TITLE_CALLS_PER_DAY", "150")))
    title_call_timeout: int = 40
    # Spoken alerts: one run of the speech stage works this long at most and then leaves the rest
    # to the next run (the unit is stopped after 900 seconds).
    speech_time_budget_seconds: float = field(default_factory=lambda: float(os.environ.get("RENBODE_SPEECH_TIME_BUDGET", "420")))
    speech_max_files_per_run: int = 60
    # One run of the speech engine works about this long, so that a new alert never waits long behind a briefing being read.
    # The greeting spoken when the app is opened; 0 leaves it to the device's own voice.
    speech_welcome: bool = field(default_factory=lambda: os.environ.get("RENBODE_SPEECH_WELCOME", "1") != "0")
    speech_slice_seconds: float = field(default_factory=lambda: float(os.environ.get("RENBODE_SPEECH_SLICE", "75")))
    title_time_budget_seconds: float = field(default_factory=lambda: float(os.environ.get("RENBODE_TITLE_TIME_BUDGET", "60")))
    # A new headline the AI has not answered for yet (busy model, time budget) is held back this
    # long before the keyword rules take it, so a story does not appear by rule and then change.
    ai_grace_minutes: int = 15
    # Conflict list, automatic entries: two countries are listed once this many reports from this
    # many different outlets name them, and stay listed this many days after that was last true.
    # With 5 reports and 3 outlets a single political event (6 reports) was listed in a real run;
    # a new conflict brings far more coverage than that, so the bar is higher.
    auto_conflict_min_reports: int = 10
    auto_conflict_min_outlets: int = 4
    auto_conflict_keep_days: int = 7
    story_window_hours: int = 48
    alert_window_hours: int = 6
    max_stories: int = 300
    http_timeout: int = 20
    sample: bool = False  # True only for the built-in placeholder data

    @property
    def llm_enabled(self) -> bool:
        models = (self.llm_model, self.llm_model_classify, self.llm_model_briefing, self.llm_model_translate)
        return bool(self.llm_base_url and self.llm_api_key and any(models))

    def model_for(self, task: str) -> str:
        """task is "classify", "briefing" or "translate".

        Falls back to the general model, then to whatever other model is set. "translate"
        first falls back to the briefing model, so two settings behave as before.
        """
        order = {
            "classify": (self.llm_model_classify, self.llm_model, self.llm_model_briefing, self.llm_model_translate),
            "briefing": (self.llm_model_briefing, self.llm_model, self.llm_model_translate, self.llm_model_classify),
            "translate": (self.llm_model_translate, self.llm_model_briefing, self.llm_model, self.llm_model_classify),
        }[task]
        return next((name for name in order if name), "")
