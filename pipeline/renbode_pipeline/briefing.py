# SPDX-License-Identifier: AGPL-3.0-only
"""Write the briefing from collected stories, then translate it into every app language."""
from __future__ import annotations

from datetime import datetime, timezone

from .config import LANGUAGES, Settings
from .llm import LLMError, chat_json

WRITE_SYSTEM = (
    "You write a neutral news briefing about armed conflicts for a general audience. "
    "Use ONLY the numbered stories you are given. Never add facts, numbers or names that are not in them. "
    "Say 'reported' or 'according to' for anything with credibility below 75, and name no winner or culprit "
    "unless the stories do. Take no side. "
    'Reply with JSON only: {"headline": str, "sections": [{"title": str, "text": str, "story_ids": [str]}]}. '
    "At most 5 sections, 2-4 sentences each, plain sentences that sound natural when read aloud."
)
TRANSLATE_SYSTEM = (
    "You are a professional news translator. Translate the JSON values into {language}. "
    "Keep the JSON keys, the story_ids and the structure exactly. Keep proper names accurate and use the "
    "usual exonyms of {language}. Translate faithfully: add nothing, drop nothing. Reply with JSON only."
)


def _story_lines(stories: list[dict], limit: int = 25) -> str:
    lines = []
    for story in stories[:limit]:
        names = ", ".join(s["name"] for s in story["sources"])
        line = (
            f"[{story['id']}] ({story['priority']}, credibility {story['credibility']['score']}) "
            f"{story['title']} — sources: {names}. {story.get('summary', '')}"
        )
        # A large story carries many headlines: a few of them tell the writer what happened next.
        others = [r["title"] for r in story.get("reports", []) if r["title"] != story["title"]][:6]
        if others:
            line += " Other headlines in this story: " + " | ".join(others)
        lines.append(line)
    return "\n".join(lines)


def extractive(stories: list[dict]) -> dict:
    """Fallback without AI: the top headlines as they were published."""
    top = stories[:5]
    return {
        "headline": "Top conflict reports",
        "sections": [
            {
                "title": ", ".join(s["name"] for s in story["sources"][:3]),
                "text": story["title"],
                "story_ids": [story["id"]],
            }
            for story in top
        ],
    }


def _valid(doc: object, known_ids: set[str]) -> bool:
    if not isinstance(doc, dict) or not isinstance(doc.get("headline"), str):
        return False
    sections = doc.get("sections")
    if not isinstance(sections, list) or not sections:
        return False
    for section in sections:
        if not isinstance(section, dict) or not isinstance(section.get("text"), str):
            return False
        section["story_ids"] = [i for i in section.get("story_ids", []) if i in known_ids]
        section.setdefault("title", "")
    return True


def rank(stories: list[dict]) -> list[dict]:
    """Most urgent and best supported first. The briefing is written from the top of this list."""
    return sorted(
        stories,
        key=lambda s: ({"high": 0, "medium": 1, "low": 2}[s["priority"]], -s["credibility"]["score"], s["id"]),
    )


def build(settings: Settings, stories: list[dict], now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    ranked = rank(stories)
    known = {s["id"] for s in ranked}
    result = {
        "id": now.strftime("%Y%m%dT%H%MZ"),
        "generated_at": now.isoformat(),
        "ai_generated": False,
        "model": None,
        "texts": {},
        "audio": {},
        "errors": [],
    }
    if not ranked:
        return result

    english = None
    if settings.llm_enabled:
        # The writing model may allow only a few requests a day and can be busy. When it fails,
        # the translation model writes instead, so the app still gets a briefing in every language.
        writers = [settings.model_for("briefing")]
        if settings.model_for("translate") not in writers:
            writers.append(settings.model_for("translate"))
        for position, model in enumerate(writers):
            last = position == len(writers) - 1
            try:
                draft = chat_json(settings, WRITE_SYSTEM, _story_lines(ranked), model=model, retries=3 if last else 2)
            except LLMError as exc:
                result["errors"].append(f"write #{position + 1}: {exc}")
                continue
            if _valid(draft, known):
                english = draft
                result["ai_generated"] = True
                result["model"] = model
                break
            result["errors"].append(f"write #{position + 1}: unexpected JSON shape")
    if english is None:
        english = extractive(ranked)
    result["texts"]["en"] = english

    if result["ai_generated"]:
        import json

        source = json.dumps(english, ensure_ascii=False)
        translator = settings.model_for("translate")
        result["model_translate"] = translator
        for code, info in LANGUAGES.items():
            if code == "en":
                continue
            try:
                translated = chat_json(settings, TRANSLATE_SYSTEM.replace("{language}", info["name"]), source, model=translator)
                if _valid(translated, known) and len(translated["sections"]) == len(english["sections"]):
                    result["texts"][code] = translated
                else:
                    result["errors"].append(f"translate {code}: unexpected JSON shape")
            except LLMError as exc:
                result["errors"].append(f"translate {code}: {exc}")
    return result


def spoken_text(doc: dict) -> str:
    parts = [doc["headline"]]
    for section in doc["sections"]:
        if section.get("title"):
            parts.append(section["title"])
        parts.append(section["text"])
    return ". ".join(p.strip().rstrip(".") for p in parts if p.strip()) + "."
