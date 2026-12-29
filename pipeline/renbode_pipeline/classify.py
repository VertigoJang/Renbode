# SPDX-License-Identifier: AGPL-3.0-only
"""Keep conflict-related items, attach countries and group items that report the same event."""
from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

# Words that mark an item as about armed conflict or its direct diplomacy.
CONFLICT_TERMS = {
    "war", "airstrike", "airstrikes", "strike", "strikes", "missile", "missiles", "drone", "drones",
    "shelling", "bombing", "bombardment", "offensive", "invasion", "troops", "frontline", "ceasefire",
    "truce", "hostilities", "militants", "insurgents", "rebels", "militia", "coup", "clashes",
    "artillery", "killed", "casualties", "siege", "occupation", "annexation", "mobilisation",
    "mobilization", "warship", "warships", "blockade", "hostage", "hostages", "peacekeepers",
    "sanctions", "nuclear", "escalation", "incursion", "battle", "fighting", "army", "military",
    # Added after the first probe with real headlines (2026-12-29): these were missed.
    "attack", "attacks", "attacked", "struck", "bomb", "bombs", "explosion", "explosions",
    "blast", "blasts", "conflict", "conflicts",
}
# Words that push an item to high priority when several outlets carry it.
URGENT_TERMS = {
    "airstrike", "airstrikes", "missile", "missiles", "invasion", "killed", "bombing", "bombardment",
    "nuclear", "coup", "offensive", "incursion", "escalation", "ceasefire", "truce",
}
STOPWORDS = {
    "the", "a", "an", "of", "in", "on", "at", "to", "for", "and", "or", "as", "is", "are", "was",
    "were", "by", "with", "from", "after", "over", "says", "say", "said", "new", "its", "his",
    "her", "that", "this", "amid", "into", "be", "has", "have", "will", "it", "but", "not",
}
_WORD = re.compile(r"[a-z][a-z'-]+")


def tokens(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in STOPWORDS and len(w) > 2}


# Names that headlines use but the country table does not list. Matching is case-sensitive,
# so "US" never matches the word "us" and "Turkey" never matches the bird in lower case.
ALIASES = {
    "US": "US", "U.S.": "US", "USA": "US", "American": "US", "Pentagon": "US",
    "UK": "GB", "Britain": "GB", "British": "GB",
    "Turkey": "TR", "Turkish": "TR", "Kremlin": "RU", "Moscow": "RU", "Kyiv": "UA",
    "Gaza": "PS", "West Bank": "PS", "Tehran": "IR", "Beijing": "CN", "Pyongyang": "KP",
    "Seoul": "KR", "Taipei": "TW", "Damascus": "SY", "Khartoum": "SD", "Sanaa": "YE",
}


class Gazetteer:
    """Finds country mentions in English text by name, alternative spelling or demonym.

    Known limit: a name that is also a person or a place elsewhere (Georgia, Jordan, Chad)
    still matches. Only reading the sentence can tell those apart.
    """

    def __init__(self, path: Path):
        self.countries = {c["code"]: c for c in json.loads(path.read_text(encoding="utf-8"))}
        demonyms: dict[str, list[str]] = {}
        for code, country in self.countries.items():
            if country.get("demonym"):
                demonyms.setdefault(country["demonym"], []).append(code)
        names: dict[str, str] = {}
        for code, country in self.countries.items():
            for name in [country["names"]["en"], *country.get("alt", [])]:
                if len(name) >= 4 and name.isascii():
                    names.setdefault(name, code)
        for demonym, codes in demonyms.items():
            if len(codes) == 1 and len(demonym) >= 4 and demonym.isascii():  # shared demonyms are ambiguous
                names.setdefault(demonym, codes[0])
        names.update(ALIASES)
        # Longest first, so "Papua New Guinea" is consumed before "Guinea" can match inside it.
        ordered = sorted(names.items(), key=lambda pair: -len(pair[0]))
        self.patterns = [(re.compile(rf"(?<![A-Za-z]){re.escape(name)}(?![A-Za-z])"), code) for name, code in ordered]

    def find(self, text: str) -> list[str]:
        hits: list[tuple[int, str]] = []
        for pattern, code in self.patterns:
            match = pattern.search(text)
            while match:
                hits.append((match.start(), code))
                text = text[: match.start()] + " " * (match.end() - match.start()) + text[match.end():]
                match = pattern.search(text)
        found: list[str] = []
        for _, code in sorted(hits):  # in the order the text mentions them
            if code not in found:
                found.append(code)
        return found


def is_conflict(item: dict) -> bool:
    return bool(tokens(item["title"] + " " + item.get("summary", "")) & CONFLICT_TERMS)


def filter_recent(items: list[dict], now: datetime, hours: int) -> list[dict]:
    cutoff = now - timedelta(hours=hours)
    kept = []
    for item in items:
        stamp = item.get("published")
        when = datetime.fromisoformat(stamp) if stamp else now
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        if cutoff <= when <= now + timedelta(hours=1):
            kept.append({**item, "published": when.isoformat()})
    return kept


def cluster(items: list[dict], threshold: float = 0.5) -> list[list[dict]]:
    """Greedy grouping by overlap of title words. The same link is only counted once."""
    seen_urls: set[str] = set()
    groups: list[tuple[set[str], list[dict]]] = []
    for item in sorted(items, key=lambda i: i["published"]):
        if item["url"] in seen_urls:
            continue
        seen_urls.add(item["url"])
        words = tokens(item["title"])
        best, best_score = None, 0.0
        for index, (group_words, _) in enumerate(groups):
            union = words | group_words
            score = len(words & group_words) / len(union) if union else 0.0
            if score > best_score:
                best, best_score = index, score
        if best is not None and best_score >= threshold:
            groups[best][0].update(words)
            groups[best][1].append(item)
        else:
            groups.append((set(words), [item]))
    return [members for _, members in groups]
