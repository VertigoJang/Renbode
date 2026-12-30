# SPDX-License-Identifier: AGPL-3.0-only
"""What governments tell their own citizens and staff about other countries.

Four foreign ministries publish their travel advice as data: the United States, the United
Kingdom, Germany and Canada. From it this module takes, for every country: how strongly each
government advises against going there, whether it has told its embassy staff to leave or
closed its embassy, and when any of that changed. A government pulling its people out is a
strong warning, not a forecast: it also happens before unrest, a coup or an epidemic, and
wars have begun without it. The app therefore shows what was ordered, by whom and when, and
leaves the conclusion to the reader.

Levels are brought to one scale: 0 nothing special, 1 be careful, 2 reconsider / only
essential travel, 3 do not travel. "partial" means the level holds for parts of the country.
"""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime

from .config import USER_AGENT

GOVERNMENTS = {
    "us": {"country": "US", "home": "https://travel.state.gov/content/travel/en/traveladvisories/traveladvisories.html"},
    "gb": {"country": "GB", "home": "https://www.gov.uk/foreign-travel-advice"},
    "de": {"country": "DE", "home": "https://www.auswaertiges-amt.de/de/ReiseUndSicherheit/reise-und-sicherheitshinweise"},
    "ca": {"country": "CA", "home": "https://travel.gc.ca/travelling/advisories"},
}
US_FEED = "https://travel.state.gov/_res/rss/TAsTWs.xml"
GB_ATOM = "https://www.gov.uk/foreign-travel-advice.atom"
GB_INDEX = "https://www.gov.uk/api/content/foreign-travel-advice"
GB_COUNTRY = "https://www.gov.uk/api/content/foreign-travel-advice/"
DE_LIST = "https://www.auswaertiges-amt.de/opendata/travelwarning"
CA_LIST = "https://data.international.gc.ca/travel-voyage/index-alpha-eng.json"

# What a government did about its own people there, read from its own words.
FLAGS = ("ordered_departure", "authorized_departure", "leave_now", "embassy_closed")
FLAG_POINTS = {"ordered_departure": 3, "authorized_departure": 2, "leave_now": 2, "embassy_closed": 1}
_US_FLAGS = {
    "ordered_departure": re.compile(r"ordered (?:the departure of )?(?:all )?non-emergency|ordered departure of|ordered [^.]{0,80}employees[^.]{0,80}to (?:leave|depart)", re.I),
    "authorized_departure": re.compile(r"authorized (?:the )?(?:voluntary )?departure|authorized [^.]{0,80}employees[^.]{0,80}to (?:leave|depart)", re.I),
    "leave_now": re.compile(r"(?:leave|depart)(?: [a-z]+){0,3} immediately|depart now|should (?:leave|depart) (?:now|as soon as)", re.I),
    "embassy_closed": re.compile(r"(?:embassy|consulates?)[^.]{0,90}suspended (?:its |their )?operations|suspended operations (?:at|of) the (?:u\.s\. )?embassy", re.I),
}
_GB_FLAGS = {
    "ordered_departure": re.compile(r"(?:embassy|consular|diplomatic) staff[^.]{0,80}(?:been|were|are being) (?:temporarily )?withdrawn|withdraw(?:n|ing)? [^.]{0,60}(?:embassy|consular|diplomatic) staff|staff and (?:their )?dependants[^.]{0,60}withdrawn", re.I),
    "leave_now": re.compile(r"(?:you should|british nationals (?:should|to)|advis\w+ [^.]{0,40}to) leave (?:now|immediately|the country (?:now|immediately))|leave now\b", re.I),
    "embassy_closed": re.compile(r"british embassy[^.]{0,80}(?:is|has|remains) (?:temporarily )?(?:closed|suspended)|embassy[^.]{0,40}has (?:temporarily )?(?:closed|suspended (?:all )?operations)", re.I),
}
_TAG = re.compile(r"<[^>]+>")
MAX_EVENTS = 120
EVENT_DAYS = 30
GB_PER_RUN = 12


def _text(markup: object) -> str:
    return " ".join(html.unescape(_TAG.sub(" ", str(markup or ""))).split())


def _flags(patterns: dict[str, re.Pattern], text: str) -> list[str]:
    return [name for name in FLAGS if name in patterns and patterns[name].search(text)]


def _iso(stamp: object) -> str | None:
    """A date as the sources write it (RFC 822, ISO, or seconds since 1970) in ISO form, UTC."""
    if isinstance(stamp, (int, float)) and stamp > 0:
        return datetime.fromtimestamp(stamp, timezone.utc).isoformat()
    text = str(stamp or "").strip()
    if not text:
        return None
    try:
        when = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            when = parsedate_to_datetime(text if ":" in text else text + " 00:00:00 GMT")
        except (TypeError, ValueError):
            return None
    return (when if when.tzinfo else when.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).isoformat()


def get(url: str, timeout: float = 45) -> bytes:
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    with urllib.request.urlopen(request, timeout=timeout) as reply:  # noqa: S310 (fixed https addresses)
        return reply.read(3_000_000)


def parse_us(body: bytes, code_of) -> dict[str, dict]:
    """The State Department's list. `code_of` turns a country's English name into its ISO code;
    the feed's own two-letter tags are not ISO codes for every country, so the name decides."""
    head = body[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in head:
        raise ValueError("feed declares a DOCTYPE/ENTITY; refused")
    found: dict[str, dict] = {}
    for item in ET.fromstring(body).iter("item"):
        title = (item.findtext("title") or "").strip()
        match = re.match(r"^(.*?)\s*[-–]\s*Level\s*([1-4])\b", title)
        code = code_of(match.group(1)) if match else None
        if not match or not code:
            continue
        words = _text(item.findtext("description"))
        entry = {"level": int(match.group(2)) - 1, "partial": bool(re.search(r"some areas have increased risk", words, re.I)),
                 "flags": _flags(_US_FLAGS, words), "updated": _iso(item.findtext("pubDate")),
                 "url": (item.findtext("link") or "").strip()}
        if code not in found or entry["level"] > found[code]["level"]:
            found[code] = entry
    if not found:
        raise ValueError("no advisory understood")
    return found


def parse_de(body: bytes) -> dict[str, dict]:
    rows = json.loads(body).get("response", {})
    found: dict[str, dict] = {}
    for key, row in rows.items() if isinstance(rows, dict) else []:
        code = str(row.get("countryCode", "")).upper() if isinstance(row, dict) else ""
        if len(code) != 2:
            continue
        if row.get("warning"):
            level, partial = 3, False
        elif row.get("partialWarning"):
            level, partial = 3, True
        elif row.get("situationWarning"):
            level, partial = 2, False
        elif row.get("situationPartWarning"):
            level, partial = 2, True
        else:
            level, partial = 0, False
        found[code] = {"level": level, "partial": partial, "flags": [], "updated": _iso(row.get("lastModified")),
                       "url": f"https://www.auswaertiges-amt.de/de/service/laender/{key}"}
    if not found:
        raise ValueError("no advisory understood")
    return found


def parse_ca(body: bytes) -> dict[str, dict]:
    rows = json.loads(body).get("data", {})
    found: dict[str, dict] = {}
    for code, row in rows.items() if isinstance(rows, dict) else []:
        if not isinstance(row, dict) or len(str(code)) != 2 or row.get("advisory-state") not in (0, 1, 2, 3):
            continue
        slug = (row.get("eng") or {}).get("url-slug", "")
        found[str(code).upper()] = {
            "level": int(row["advisory-state"]), "partial": False, "flags": [],
            # A stronger warning for a region is not a level of its own in this list: it is noted.
            "regional": bool(row.get("has-regional-advisory")),
            "updated": _iso((row.get("date-published") or {}).get("timestamp")),
            "url": f"https://travel.gc.ca/destinations/{slug}" if re.fullmatch(r"[a-z0-9-]+", slug or "") else GOVERNMENTS["ca"]["home"],
        }
    if not found:
        raise ValueError("no advisory understood")
    return found


GB_LEVELS = {
    "avoid_all_travel_to_whole_country": (3, False), "avoid_all_travel_to_parts": (3, True),
    "avoid_all_but_essential_travel_to_whole_country": (2, False), "avoid_all_but_essential_travel_to_parts": (2, True),
}


def parse_gb_country(body: bytes) -> tuple[str, dict]:
    """One country's page of the Foreign Office. Returns its English name and the entry."""
    doc = json.loads(body)
    details = doc.get("details") if isinstance(doc.get("details"), dict) else {}
    level, partial = 0, False
    for status in details.get("alert_status") or []:
        candidate = GB_LEVELS.get(status)
        if candidate and (candidate[0], not candidate[1]) > (level, not partial):
            level, partial = candidate
    # Only what the page says now: its first parts and the latest change note, not the notes of earlier years.
    parts = details.get("parts") if isinstance(details.get("parts"), list) else []
    words = _text(details.get("change_description")) + " " + " ".join(_text(part.get("body")) for part in parts[:2] if isinstance(part, dict))
    name = str((details.get("country") or {}).get("name") or doc.get("title") or "")
    slug = str((details.get("country") or {}).get("slug") or "")
    return name, {"level": level, "partial": partial, "flags": _flags(_GB_FLAGS, words),
                  "updated": _iso(doc.get("public_updated_at") or doc.get("updated_at")),
                  "url": f"https://www.gov.uk/foreign-travel-advice/{slug}" if re.fullmatch(r"[a-z0-9-]+", slug) else GOVERNMENTS["gb"]["home"]}


def parse_gb_index(body: bytes) -> list[str]:
    children = (json.loads(body).get("links") or {}).get("children") or []
    slugs = [str(child.get("base_path", "")).rsplit("/", 1)[-1] for child in children if isinstance(child, dict)]
    return sorted({slug for slug in slugs if re.fullmatch(r"[a-z0-9-]+", slug)})


def parse_gb_atom(body: bytes) -> dict[str, str]:
    """Which country pages changed lately: {slug: time of the change}."""
    head = body[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in head:
        raise ValueError("feed declares a DOCTYPE/ENTITY; refused")
    changed: dict[str, str] = {}
    space = "{http://www.w3.org/2005/Atom}"
    for entry in ET.fromstring(body).iter(space + "entry"):
        link = next((node.attrib.get("href", "") for node in entry.iter(space + "link") if node.attrib.get("rel") == "alternate"), "")
        slug = link.rstrip("/").rsplit("/", 1)[-1]
        if re.fullmatch(r"[a-z0-9-]+", slug):
            changed.setdefault(slug, entry.findtext(space + "updated") or "")
    return changed


def read_all(memory: dict, code_of, now: datetime, fetch=get) -> dict[str, str]:
    """Asks every government and puts what it says into memory["gov"][government][country].
    A government that does not answer keeps what it said last time. Returns {government: error}."""
    table: dict = memory.setdefault("gov", {})
    errors: dict[str, str] = {}
    for gov, url, parse in (("us", US_FEED, lambda body: parse_us(body, code_of)), ("de", DE_LIST, parse_de), ("ca", CA_LIST, parse_ca)):
        try:
            table[gov] = parse(fetch(url))
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError, ET.ParseError, KeyError, AttributeError, TypeError) as exc:
            errors[gov] = f"{type(exc).__name__}: {exc}"[:160]
    # The United Kingdom has one page per country: the pages that changed are read at once, the
    # others a few per run, so that the whole list is gone through about twice a day.
    try:
        book = memory.setdefault("gb", {})
        if not book.get("slugs") or book.get("slugs_day") != now.strftime("%Y-%m-%d"):
            book["slugs"], book["slugs_day"] = parse_gb_index(fetch(GB_INDEX)), now.strftime("%Y-%m-%d")
        changed = parse_gb_atom(fetch(GB_ATOM))
        seen: dict = book.setdefault("seen", {})
        due = [slug for slug, stamp in changed.items() if seen.get(slug) != stamp and slug in book["slugs"]]
        start = int(book.get("next", 0)) % max(1, len(book["slugs"]))
        turn = [slug for slug in (book["slugs"][start:] + book["slugs"][:start])[:GB_PER_RUN] if slug not in due]
        book["next"] = (start + GB_PER_RUN) % max(1, len(book["slugs"]))
        pages: dict = table.setdefault("gb", {})
        by_slug: dict = book.setdefault("codes", {})
        for slug in due[:20] + turn:
            name, entry = parse_gb_country(fetch(GB_COUNTRY + slug))
            code = code_of(name)
            if code:
                pages[code] = entry
                by_slug[slug] = code
            if slug in changed:
                seen[slug] = changed[slug]
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError, ET.ParseError, KeyError, AttributeError, TypeError) as exc:
        errors["gb"] = f"{type(exc).__name__}: {exc}"[:160]
    return errors


def note_changes(before: dict, after: dict, events: list[dict], now: datetime) -> list[dict]:
    """Compares what each government said last time with what it says now and writes down what
    changed: a level raised or lowered, or a new step about its own people (a flag). A country
    seen for the first time is the starting point, not a change."""
    stamp = now.isoformat()
    for gov, countries in after.items():
        earlier = before.get(gov)
        if not isinstance(earlier, dict) or not earlier:
            continue
        for code, entry in countries.items():
            old = earlier.get(code)
            if not isinstance(old, dict):
                continue
            if entry["level"] != old.get("level"):
                events.append({"time": stamp, "gov": gov, "code": code, "kind": "raised" if entry["level"] > old.get("level", 0) else "lowered",
                               "from": old.get("level", 0), "to": entry["level"], "url": entry.get("url", "")})
            for flag in entry.get("flags", []):
                if flag not in old.get("flags", []):
                    events.append({"time": stamp, "gov": gov, "code": code, "kind": "flag", "flag": flag, "url": entry.get("url", "")})
    cutoff = (now - timedelta(days=EVENT_DAYS)).isoformat()
    events[:] = [event for event in events if event.get("time", "") >= cutoff][-MAX_EVENTS:]
    return events


def score(levels: dict[str, dict]) -> int:
    """How much the governments' steps add up to for one country: their levels, and more for
    what they did about their own people."""
    # A level that holds for parts of a country only counts one step lower.
    return sum(max(0, entry["level"] - (1 if entry.get("partial") else 0)) + sum(FLAG_POINTS[flag] for flag in entry.get("flags", []))
               for entry in levels.values())


def publish(table: dict, events: list[dict], names: dict[str, dict], errors: dict[str, str], now: datetime, limit: int = 60) -> dict:
    """The public file: the countries where the steps add up to something, strongest first, the
    changes of the last weeks, and which governments answered."""
    by_country: dict[str, dict[str, dict]] = {}
    for gov, countries in table.items():
        for code, entry in countries.items() if isinstance(countries, dict) else []:
            if code in names and code != GOVERNMENTS.get(gov, {}).get("country"):
                by_country.setdefault(code, {})[gov] = entry
    rows = []
    for code, levels in by_country.items():
        total = score(levels)
        strongest = max((entry["level"] for entry in levels.values() if not entry.get("partial")), default=0)
        flagged = any(entry.get("flags") for entry in levels.values())
        if strongest >= 3 or flagged or total >= 6:
            rows.append({"code": code, "names": names[code]["names"], "score": total, "levels": levels})
    rows.sort(key=lambda row: (-row["score"], row["code"]))
    return {
        "generated_at": now.isoformat(),
        "governments": {gov: {"names": names.get(info["country"], {}).get("names", {"en": gov.upper()}), "home": info["home"],
                              "countries": len(table.get(gov, {})), **({"error": True} if gov in errors else {})}
                        for gov, info in GOVERNMENTS.items()},
        "countries": rows[:limit],
        "events": [{**event, "names": names[event["code"]]["names"]} for event in reversed(events) if event.get("code") in names],
    }
