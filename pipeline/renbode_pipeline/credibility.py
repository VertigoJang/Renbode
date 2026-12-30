# SPDX-License-Identifier: AGPL-3.0-only
"""Score how well a story is supported.

The score weighs WHO reports a story and HOW MANY independent newsrooms carry it.
It is a reading aid, never proof: every factor is returned so the app can show it.
"""
from __future__ import annotations

from .classify import URGENT_TERMS, tokens

# Tier 1: wire services and official bodies. Tier 2: major newsrooms. Tier 3: specialist. Tier 4: other.
TIER_POINTS = {1: 100, 2: 80, 3: 60, 4: 40}
WEIGHT_TIER = 0.5
WEIGHT_CORROBORATION = 0.4
WEIGHT_OFFICIAL = 0.1
CORROBORATION_CAP = 4  # independent newsrooms beyond this add nothing
STATE_ONLY_CAP = 55    # a story carried only by state-run media cannot score above this
# What only observers say (reporters, analysts and monitoring groups on a social network, no
# newsroom and no official body yet) is unverified. Its score counts how many independent
# observers say it and how well known the best of them is, and stays below a newsroom's.
OBSERVER_BASE = 20
OBSERVER_EACH = 12        # per independent observer, up to three
OBSERVER_RANK = {1: 10, 2: 5}
OBSERVER_DOUBT = 12       # taken off when a post itself says it is hearsay
UNVERIFIED_CAP = 50


def observer_score(observers: list[dict], doubtful: bool = False) -> dict:
    owners = {s.get("owner") or s["id"] for s in observers}
    best_tier = min(int(s.get("tier", 4)) for s in observers)
    value = OBSERVER_BASE + OBSERVER_EACH * min(len(owners), 3) + OBSERVER_RANK.get(best_tier, 0) - (OBSERVER_DOUBT if doubtful else 0)
    return {
        "score": max(0, min(value, UNVERIFIED_CAP)),
        "level": "low",
        "factors": {"independent_sources": len(owners), "best_tier": best_tier, "official_source": False,
                    "state_media_only": False, "unverified": True, "observers": len(owners)},
    }


def score(members: list[dict], sources: dict[str, dict], doubtful: bool = False) -> dict:
    everyone = [sources[m["source_id"]] for m in members if m["source_id"] in sources]
    if not everyone:
        return {"score": 0, "level": "low", "factors": {}}
    # Newsrooms and official bodies decide the score. Observers count only while nobody else reports it.
    used = [s for s in everyone if s.get("type") != "observer"]
    if not used:
        return observer_score(everyone, doubtful)
    observers = len({s.get("owner") or s["id"] for s in everyone if s.get("type") == "observer"})
    # Outlets with the same owner are one voice, not several.
    owners = {s.get("owner") or s["id"] for s in used}
    best_tier = min(int(s.get("tier", 4)) for s in used)
    official = any(s.get("type") == "official" for s in used)
    state_only = all(s.get("type") == "state_media" for s in used)

    corroboration = min(len(owners), CORROBORATION_CAP) / CORROBORATION_CAP * 100
    value = (
        TIER_POINTS[best_tier] * WEIGHT_TIER
        + corroboration * WEIGHT_CORROBORATION
        + (100 if official else 0) * WEIGHT_OFFICIAL
    )
    if state_only:
        value = min(value, STATE_ONLY_CAP)
    value = round(value)
    level = "high" if value >= 75 else "medium" if value >= 55 else "low"
    return {
        "score": value,
        "level": level,
        "factors": {
            "independent_sources": len(owners),
            "best_tier": best_tier,
            "official_source": official,
            "state_media_only": state_only,
            **({"observers": observers} if observers else {}),
        },
    }


def priority(members: list[dict], credibility: dict) -> str:
    words: set[str] = set()
    for member in members:
        words |= tokens(member["title"])
    urgent = bool(words & URGENT_TERMS)
    independent = credibility["factors"].get("independent_sources", 0)
    if urgent and independent >= 2:
        return "high"
    if urgent or independent >= 2:
        return "medium"
    return "low"
