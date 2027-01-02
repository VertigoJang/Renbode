# SPDX-License-Identifier: AGPL-3.0-only
"""How intense a conflict is right now, as far as the reports of the last two days show.

This is a measure of reporting, made by fixed rules from what the pipeline already knows. It is
not a count of deaths and not a forecast. Four things are added up to a score from 0 to 100:

    volume    how many reports there are                     1.5 a report, at most 30
    breadth   how many different outlets carry them          4 an outlet,  at most 20
    urgency   how many stories were judged urgent            8 a story (2 for "medium"), at most 30
    violence  how many headlines name fighting or deaths     4 a story,    at most 20

Levels: 0 nothing reported, 1 watch (score under 25), 2 tense (25-49), 3 escalating (50-74),
4 severe (75 and more). The parts of the sum are published with the score.
"""
from __future__ import annotations

import json
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

LEVELS = ((75, 4), (50, 3), (25, 2), (0, 1))
_VIOLENCE_EN = re.compile(
    r"\b(kill(?:s|ed|ing)?|dead|deaths?|died|dies|wounded|casualt(?:y|ies)|massacre|air ?strikes?|strikes?|struck|missiles?|"
    r"drone attacks?|shell(?:s|ed|ing)|bomb(?:s|ed|ing|ings)?|explosions?|offensive|invasion|invad(?:e|es|ed)|assault|"
    r"clash(?:es)?|fighting|battle|attack(?:s|ed)?|raid(?:s|ed)?)\b", re.IGNORECASE)
_VIOLENCE_KO = ("사망", "숨져", "숨졌", "사상자", "공습", "폭격", "미사일", "포격", "교전", "침공", "공격", "폭발", "피격", "전투")


def violent(title: str) -> bool:
    """Does a headline name fighting or deaths? English and Korean words only."""
    return bool(_VIOLENCE_EN.search(title)) or any(word in title for word in _VIOLENCE_KO)


def measure(stories: list[dict], owners: dict[str, str] | None = None) -> dict:
    """Score, level and the parts of the sum for the stories of one conflict.
    `owners` maps a source id to its owner, so that outlets of one owner count once."""
    owners = owners or {}
    if not stories:
        return {"level": 0, "score": 0, "factors": {"reports": 0, "outlets": 0, "urgent": 0, "violent": 0}}
    reports = sum(story.get("report_count", 1) for story in stories)
    # Outlets of one owner count once, as everywhere else.
    outlets = len({owners.get(source.get("id"), source.get("owner") or source.get("id") or source.get("name"))
                   for story in stories for source in story.get("sources", [])})
    urgent = sum(1 for story in stories if story.get("priority") == "high")
    medium = sum(1 for story in stories if story.get("priority") == "medium")
    fights = sum(1 for story in stories if violent(story.get("title", "")))
    score = round(min(30, reports * 1.5) + min(20, outlets * 4) + min(30, urgent * 8 + medium * 2) + min(20, fights * 4))
    level = next(grade for floor, grade in LEVELS if score >= floor)
    return {"level": level, "score": score, "factors": {"reports": reports, "outlets": outlets, "urgent": urgent, "violent": fights}}


def areas(countries: list[str], stories: list[dict], theatre: list[str] | None = None) -> list[str]:
    """The countries to mark on the map for a conflict: where it happens, not every party to it.

    A hand-written entry may name them (`theatre`). Otherwise the labelling step's order decides:
    it puts the most relevant country of a report first, so a country that is first in at least
    three of ten reports counts as a place where it happens. With no reports, all are kept.
    """
    if theatre:
        return [code for code in theatre if code in countries] or list(countries)
    first = Counter(story["countries"][0] for story in stories if story.get("countries") and story["countries"][0] in countries)
    if not first:
        return list(countries)
    floor = max(1, 0.3 * sum(first.values()))
    kept = [code for code in countries if first[code] >= floor]
    return kept or [first.most_common(1)[0][0]]


@lru_cache(maxsize=1)
def _all_shapes() -> dict:
    path = Path(__file__).resolve().parent.parent / "data" / "shapes.json"
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("shapes", {})
    except (OSError, ValueError):
        return {}


def shapes_for(conflicts: list[dict]) -> dict[str, list]:
    """Outlines of the countries that are marked for a conflict of level 1 or more. The terminal
    program hatches exactly inside them; it has no map of its own to tell countries apart."""
    wanted = {code for conflict in conflicts if (conflict.get("intensity") or {}).get("level", 0) > 0 for code in conflict.get("areas", [])}
    shapes = _all_shapes()
    return {code: shapes[code] for code in sorted(wanted) if code in shapes}
