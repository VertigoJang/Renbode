# SPDX-License-Identifier: AGPL-3.0-only
"""Spoken notices: things worth saying aloud that are not a news report.

Three kinds, each made by the stage that sees it happen:
    intensity  a listed conflict rose by a level (news stage)
    sign       a government took a step about its own people in a country, or raised its
               warning to the highest level (advisories stage)
    market     a market figure moved unusually far in a day (markets stage)

A notice is an entry of alerts.json like a breaking report, with `kind` set, so the sound files,
the web app and the terminal program treat it the same way; it is announced as a notice, not as
breaking news, and never asks for an extra briefing. The sentences are fixed templates in the ten
languages (data/notice_words.json); nothing here asks the AI.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

from .config import LANGUAGES

KEEP_HOURS = 6
KEEP_COUNT = 8
# How far a figure must move in a day to be said aloud, in percent (its id in markets.json, or its group).
MARKET_MOVES = {"VIXCLS": 15.0, "RBRTE": 5.0, "RWTC": 5.0, "RNGWHHD": 8.0, "GOLD": 3.0, "indices": 2.5, "fx": 1.5}


@lru_cache(maxsize=1)
def words() -> dict:
    path = Path(__file__).resolve().parent.parent / "data" / "notice_words.json"
    return json.loads(path.read_text(encoding="utf-8"))["words"]


def _notice(kind: str, key: str, now: datetime, texts: dict[str, str], countries: list[str] | None = None) -> dict:
    ident = hashlib.sha256(f"{kind}|{key}".encode()).hexdigest()[:12]
    return {"story_id": f"notice-{kind}-{ident}", "kind": kind, "title": texts["en"], "lang": "en",
            "titles": {lang: text for lang, text in texts.items() if lang != "en"}, "time": now.isoformat(),
            "credibility": 0, "countries": countries or [], "outlets": 0}


def _name(names: dict, lang: str) -> str:
    return names.get(lang) or names.get("en") or next(iter(names.values()), "")


def intensity_rises(conflicts: list[dict], remembered: dict[str, int], now: datetime) -> list[dict]:
    """Notices for conflicts whose level is higher than at the last look, from level 2 upwards.
    `remembered` (conflict id -> level) is brought up to date; a conflict seen for the first time
    is a starting point, not a rise."""
    made = []
    for conflict in conflicts:
        level = int((conflict.get("intensity") or {}).get("level") or 0)
        before = remembered.get(conflict["id"])
        remembered[conflict["id"]] = level
        if before is None or level <= before or level < 2:
            continue
        texts = {lang: words()[lang]["intensity"].format(name=_name(conflict.get("names", {}), lang), n=level, word=words()[lang]["levels"][level - 1])
                 for lang in LANGUAGES}
        made.append(_notice("intensity", f"{conflict['id']}|{level}|{now.date()}", now, texts, conflict.get("areas") or conflict.get("countries")))
    for gone in set(remembered) - {conflict["id"] for conflict in conflicts}:
        del remembered[gone]
    return made


def sign_events(events: list[dict], governments: dict, now: datetime) -> list[dict]:
    """Notices for the advisory changes just seen: every step about a government's own people,
    and a warning raised to the highest level."""
    made = []
    for event in events:
        gov = (governments.get(event.get("gov")) or {}).get("names") or {}
        if event.get("kind") == "flag" and event.get("flag") in words()["en"]["flags"]:
            texts = {lang: words()[lang]["step"].format(gov=_name(gov, lang), country=_name(event.get("names", {}), lang), what=words()[lang]["flags"][event["flag"]])
                     for lang in LANGUAGES}
        elif event.get("kind") == "raised" and event.get("to") == 3:
            texts = {lang: words()[lang]["raised"].format(gov=_name(gov, lang), country=_name(event.get("names", {}), lang), n=3) for lang in LANGUAGES}
        else:
            continue
        made.append(_notice("sign", f"{event.get('gov')}|{event.get('code')}|{event.get('kind')}|{event.get('flag', event.get('to'))}|{now.date()}", now, texts, [event.get("code", "")]))
    return made


def market_moves(items: list[dict], now: datetime) -> list[dict]:
    """Notices for figures that moved at least their threshold against the day before. One a figure and day."""
    made = []
    for item in items:
        floor = MARKET_MOVES.get(item.get("id"), MARKET_MOVES.get(item.get("group")))
        change = item.get("change")
        if floor is None or change is None or abs(change) < floor:
            continue
        texts = {lang: words()[lang]["up" if change > 0 else "down"].format(name=item.get("name", ""), x=f"{abs(change):.1f}") for lang in LANGUAGES}
        made.append(_notice("market", f"{item.get('id')}|{item.get('date')}", now, texts))
    return made


def remember(state, new: list[dict], now: datetime) -> list[dict]:
    """Adds the new notices to the ones kept between runs and returns those still worth saying:
    the newest first, none older than KEEP_HOURS, none twice."""
    kept = list(state.load("notices.json", {}).get("items", []))
    # What was said once is not said again, also after it has left the list (a market figure keeps
    # its date over a weekend; the stage would make the same notice every hour).
    said = state.load("notices_said.json", {})
    fresh = [item for item in new if item["story_id"] not in said]
    for item in fresh:
        said[item["story_id"]] = item["time"]
    week = (now - timedelta(days=7)).isoformat()
    state.save("notices_said.json", {ident: stamp for ident, stamp in said.items() if stamp >= week})
    kept += fresh
    cutoff = (now - timedelta(hours=KEEP_HOURS)).isoformat()
    kept = sorted((item for item in kept if item.get("time", "") >= cutoff), key=lambda item: item["time"], reverse=True)[:KEEP_COUNT]
    state.save("notices.json", {"items": kept})
    return [dict(item) for item in kept]
