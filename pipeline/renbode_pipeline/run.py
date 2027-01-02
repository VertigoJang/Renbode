# SPDX-License-Identifier: AGPL-3.0-only
"""Command line entry point.

  python -m renbode_pipeline.run news      --out /var/www/renbode/data
  python -m renbode_pipeline.run aircraft  --out /var/www/renbode/data
  python -m renbode_pipeline.run briefing  --out /var/www/renbode/data
  python -m renbode_pipeline.run all       --out web/public/data --fixtures tests/fixtures --sample

Working files (feed cache, counters, briefing requests) go to --state, never to the web folder.

Every stage writes complete JSON files and replaces the old ones in one step, so the web app
never reads a half-written file.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import hashlib
import http.client
import json
import re
import os
import socket
import sys
import tempfile
import time
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import advisories as advisories_mod
from . import ai_classify
from . import aircraft as aircraft_mod
from . import intensity as intensity_mod
from . import notices as notices_mod
from . import briefing as briefing_mod
from . import markets as markets_mod
from . import social as social_mod
from . import titles as titles_mod
from . import speech as speech_mod
from . import tts
from .classify import Gazetteer, cluster, filter_recent, is_conflict, tokens
from .config import LANGUAGES, Settings
from .credibility import priority, score
from .fetch import fetch_all, load_feeds, parse_feed
from .llm import chat_json

PRIORITY_ORDER = {"high": 0, "medium": 1, "low": 2}
ATTRIBUTION = [
    "News: headlines and links belong to their publishers",
    "Aircraft: adsb.lol (ODbL)",
    "Posts: their writers, read through Bluesky's public service",
    "Travel advice: U.S. Department of State, UK FCDO (OGL v3.0), German Federal Foreign Office, Global Affairs Canada",
    "Markets: FRED (Federal Reserve Bank of St. Louis), U.S. Energy Information Administration, European Central Bank",
    "Country data: mledoze/countries (ODbL)",
    "Map: Natural Earth (public domain)",
    "Satellite imagery: NASA Earth Observatory (Blue Marble, Earth at Night)",
]


def write_json(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    handle, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(handle, "w", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, separators=(",", ":"))
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)


def read_json(path: Path, default: object) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


class State:
    """Small JSON files kept outside the web folder. With no folder nothing is remembered."""

    def __init__(self, folder: Path | None):
        self.folder = folder
        self._held = 0

    @contextlib.contextmanager
    def publishing(self):
        """One stage at a time reads, changes and writes alerts.json and listen.json.

        The news stage and the speech stage run at the same time. Without this the speech stage
        could read the alert list, the news stage write a newer one, and the speech stage write
        its older copy back with the sound files added: a new alert would be gone until the next
        news run. May be entered again by the stage that holds it."""
        if not self.folder or self._held:
            self._held += 1
            try:
                yield
            finally:
                self._held -= 1
            return
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            # Opened for reading: that is enough to lock, and it also works on a file that another
            # account made (somebody ran a stage by hand as root).
            handle = os.open(self.folder / "publish.lock", os.O_RDONLY | os.O_CREAT, 0o644)
        except OSError:
            handle = None  # no lock to be had: carry on as before rather than stop the stage
        try:
            if handle is not None:
                fcntl.flock(handle, fcntl.LOCK_EX)
            self._held = 1
            yield
        finally:
            self._held = 0
            if handle is not None:
                os.close(handle)  # closing gives the lock back

    def load(self, name: str, default: dict) -> dict:
        if not self.folder:
            return default
        data = read_json(self.folder / name, default)
        return data if isinstance(data, dict) else default

    def save(self, name: str, data: dict) -> None:
        if self.folder:
            write_json(self.folder / name, data)


# Order of a story's source list: the best tier first, and within a tier wire services and
# official bodies, then independent newsrooms, then publicly or state funded ones, then state media.
TYPE_ORDER = {"wire": 0, "official": 0, "independent": 1, "public_or_state_funded": 2, "state_media": 3}
# Whose headline names a story: a newsroom's report before an official body's statement, because
# a statement is one party's words about the event. The kind of outlet counts before its tier.
LEAD_ORDER = {"wire": 0, "independent": 1, "public_or_state_funded": 2, "official": 3, "state_media": 4, "observer": 5}


# Markers of live pages, replays, picture galleries and wire revisions. Such a headline may be
# part of a story but should not stand for it when a plain one exists.
_NOISY_START = ("live", "🔴", "replay", "photos", "photo", "watch", "video", "(lead)", "(2nd ld)", "(3rd ld)", "(4th ld)", "(urgent)")
MAX_REPORTS_SHOWN = 30


_LIVE = re.compile(r"\blive\s*[:–—-]|[–—-]\s*live$|\blive (?:blog|updates?|coverage)\b", re.IGNORECASE)


def _noisy(title: str) -> bool:
    text = title.strip().lower()
    return text.startswith(_NOISY_START) or bool(_LIVE.search(title.strip()))


def pick_lead(members: list[dict], sources: dict[str, dict], urgent_ids: frozenset[str] | set[str] = frozenset()) -> dict:
    """The report whose headline stands for the whole story.

    Reports the AI marked as the incident itself ("urgent": happening now) come first, so a large
    story is named by the event and not by one of its many explainers. With three or more
    candidates it is one of the most typical headlines (the most words in common with the
    others), so one unusual angle or one outlet's strong wording does not name the story.
    Among those, LEAD_ORDER decides.
    """
    def rank(member: dict) -> tuple:
        src = sources[member["source_id"]]
        return (LEAD_ORDER.get(src.get("type", "independent"), 1), int(src.get("tier", 4)), member["published"])

    pool = [m for m in members if not _noisy(m["title"])] or members
    # A headline in English names the story when there is one: it is what the other languages are made from.
    pool = [m for m in pool if sources[m["source_id"]].get("lang", "en") == "en"] or pool
    pool = [m for m in pool if m["id"] in urgent_ids] or pool
    if len(pool) >= 3:
        words = [tokens(m["title"]) for m in pool]
        central = []
        for i, mine in enumerate(words):
            total = sum(len(mine & other) / len(mine | other) for j, other in enumerate(words) if j != i and (mine | other))
            central.append(total)
        best = max(central)
        if best > 0:
            pool = [m for m, value in zip(pool, central) if value >= best * 0.8]
    return min(pool, key=rank)


def _story(members: list[dict], sources: dict[str, dict], story_id: str, countries: list[str], cred: dict, prio: str, by: str,
           urgent_ids: frozenset[str] | set[str] = frozenset()) -> dict:
    members.sort(key=lambda m: (int(sources[m["source_id"]].get("tier", 4)),
                                TYPE_ORDER.get(sources[m["source_id"]].get("type", "independent"), 1), m["published"]))
    lead = pick_lead(members, sources, urgent_ids)
    seen: set[str] = set()
    source_list = []
    for member in members:
        src = sources[member["source_id"]]
        if src["id"] in seen:
            continue
        seen.add(src["id"])
        source_list.append({"id": src["id"], "name": src["name"], "type": src.get("type", "independent"), "url": member["url"],
                            **({"social": src["social"]} if src.get("social") else {})})
    return {
        "id": story_id,
        "title": lead["title"],
        "lang": sources[lead["source_id"]].get("lang", "en"),
        "summary": lead.get("summary", ""),
        "published": min(m["published"] for m in members),
        "updated": max(m["published"] for m in members),
        "countries": countries[:4],
        "sources": source_list,
        # Every headline in the story, newest first, so the app can show what each outlet wrote.
        "report_count": len(members),
        "reports": [
            {"source": sources[m["source_id"]]["name"], "title": m["title"], "url": m["url"], "published": m["published"]}
            for m in sorted(members, key=lambda m: m["published"], reverse=True)[:MAX_REPORTS_SHOWN]
        ],
        "credibility": cred,
        "priority": prio,
        "classified_by": by,  # "ai" or "rule": how this story was selected and grouped
        # Only observers say it so far: no newsroom and no official body.
        **({"unverified": True} if cred["factors"].get("unverified") else {}),
    }


def build_stories(items: list[dict], feeds: list[dict], gazetteer: Gazetteer, settings: Settings, now: datetime,
                  decisions: dict[str, dict] | None = None, held: list[str] | None = None) -> list[dict]:
    """Items with an AI decision follow it. Items without one fall back to the keyword rules;
    a social-media post is never judged by keyword rules. A story that only observers carry is
    left out while its score is below settings.unverified_min_score (its id goes into `held`)."""
    sources = {f["id"]: f for f in feeds}
    decisions = decisions or {}
    groups: dict[str, list[dict]] = {}
    undecided: list[dict] = []
    seen_urls: set[str] = set()
    for item in sorted(filter_recent(items, now, settings.story_window_hours), key=lambda i: i["published"]):
        if item["url"] in seen_urls or item["source_id"] not in sources:
            continue
        seen_urls.add(item["url"])
        decision = decisions.get(item["id"])
        if decision is None:
            fresh = now - datetime.fromisoformat(item["published"]) < timedelta(minutes=settings.ai_grace_minutes)
            if settings.llm_enabled and fresh:
                continue  # the AI gets another chance on the next runs
            if sources[item["source_id"]].get("social"):
                continue  # a post needs the AI's reading: without it, it is not shown
            if is_conflict(item):
                undecided.append(item)
        elif decision.get("conflict"):
            groups.setdefault(decision["group"], []).append(item)
    stories = []
    for group_id, members in groups.items():
        cred = score(members, sources, doubtful=any(decisions[m["id"]].get("doubt") for m in members))
        if cred["factors"].get("unverified") and cred["score"] < settings.unverified_min_score:
            if held is not None:
                held.append(f"score {cred['score']}: {members[-1]['title'][:140]}")
            continue  # too little support yet: it appears when another observer or a newsroom reports it
        # The countries the story is about: those named most often. In a large story a country
        # that only a few reports mention (a reaction from abroad) is left out.
        mentions: dict[str, int] = {}
        for member in members:
            for code in decisions[member["id"]].get("countries", []):
                mentions[code] = mentions.get(code, 0) + 1
        needed = max(1, -(-len(members) * 15 // 100))
        countries = [code for code, count in sorted(mentions.items(), key=lambda pair: -pair[1]) if count >= needed]
        urgent_ids = {m["id"] for m in members if decisions[m["id"]].get("urgent")}
        independent = cred["factors"].get("independent_sources", 0)
        prio = "high" if urgent_ids and independent >= 2 else "medium" if urgent_ids or independent >= 2 else "low"
        stories.append(_story(members, sources, group_id, countries, cred, prio, "ai", urgent_ids))
    for members in cluster(undecided):
        cred = score(members, sources)
        text = " ".join(m["title"] + " " + m.get("summary", "") for m in members)
        story_id = hashlib.sha1(min(members, key=lambda m: (m["published"], m["url"]))["url"].encode()).hexdigest()[:12]
        stories.append(_story(members, sources, story_id, gazetteer.find(text), cred, priority(members, cred), "rule"))
    stories.sort(key=lambda s: s["updated"], reverse=True)
    return stories[: settings.max_stories]


def _timeline_row(story: dict) -> dict:
    return {"story_id": story["id"], "time": story["published"], "title": story["title"],
            "credibility": story["credibility"]["score"], "priority": story["priority"]}


def _auto_entry(key: str, pair: tuple[str, ...], names: dict[str, dict], members: list[dict], reports: int, outlets: int,
                owners: dict[str, str] | None = None) -> dict:
    """An automatic entry is named by its countries only, in every language, never as a "war"."""
    languages = names[pair[0]]["names"]
    return {
        "id": key,
        "names": {lang: " – ".join(names[code]["names"].get(lang, names[code]["names"]["en"]) for code in pair) for lang in languages},
        "countries": list(pair), "keywords": [], "status": "auto", "parties": [], "background": {},
        "timeline": [_timeline_row(s) for s in members][:40], "story_count": len(members),
        "report_count": reports, "outlet_count": outlets,
        "intensity": intensity_mod.measure(members, owners), "areas": intensity_mod.areas(list(pair), members),
    }


def build_conflicts(registry: list[dict], stories: list[dict], names: dict[str, dict] | None = None,
                    settings: Settings | None = None, remembered: dict | None = None, now: datetime | None = None,
                    owners: dict[str, str] | None = None) -> list[dict]:
    """The conflict list: the hand-written entries, and before them entries added automatically
    for countries that are in the news now but in no hand-written entry.

    An automatic entry is made from the volume of reports alone: stories that fit no hand-written
    entry are put together by the two countries they name most, and a pair is listed once enough
    reports from enough different outlets have come in. It carries no name of a war, only the
    country names, and is marked status "auto". `remembered` (kept between runs) lets a listed
    entry stay for some days after the reports thin out, so it does not come and go.
    `names` maps a country code to its names per language; without it nothing is added.
    """
    result = []
    covered: set[str] = set()
    for entry in registry:
        keywords = [k.lower() for k in entry.get("keywords", [])]
        codes = set(entry.get("countries", []))
        timeline = []
        members = []
        reports = 0
        for story in stories:
            title = story["title"].lower()
            # A country match alone is too loose; the story must also hit a keyword when keywords exist.
            country_hit = bool(codes & set(story["countries"]))
            keyword_hit = any(k in title for k in keywords)
            if (country_hit and (keyword_hit or not keywords)) or (keyword_hit and not codes):
                timeline.append(_timeline_row(story))
                members.append(story)
                reports += story.get("report_count", 1)
                covered.add(story["id"])
        result.append({**entry, "timeline": timeline[:40], "story_count": len(timeline), "report_count": reports,
                       "intensity": intensity_mod.measure(members, owners),
                       "areas": intensity_mod.areas(entry.get("countries", []), members, entry.get("theatre"))})
    if names is None:
        return result

    settings = settings or Settings(out_dir=Path("."))
    now = now or datetime.now(timezone.utc)
    remembered = remembered if remembered is not None else {}
    grouped: dict[tuple[str, ...], list[dict]] = {}
    for story in stories:
        pair = tuple(sorted(code for code in story["countries"][:2] if code in names))
        if story["id"] not in covered and pair:
            grouped.setdefault(pair, []).append(story)
    automatic = []
    for pair, members in grouped.items():
        key = "auto-" + "-".join(pair)
        reports = sum(s.get("report_count", 1) for s in members)
        outlets = {src["id"] for s in members for src in s["sources"]}
        if reports >= settings.auto_conflict_min_reports and len(outlets) >= settings.auto_conflict_min_outlets:
            remembered[key] = now.isoformat()
        if key not in remembered:
            continue
        automatic.append(_auto_entry(key, pair, names, members, reports, len(outlets), owners))
    # An entry whose reports have all aged out stays listed, empty, until its time is up.
    limit = (now - timedelta(days=settings.auto_conflict_keep_days)).isoformat()
    listed = {entry["id"] for entry in automatic}
    for key in list(remembered):
        if remembered[key] < limit:
            del remembered[key]
        elif key not in listed:
            pair = tuple(key.removeprefix("auto-").split("-"))
            if all(code in names for code in pair):
                automatic.append(_auto_entry(key, pair, names, [], 0, 0))
    automatic.sort(key=lambda entry: (-entry["report_count"], entry["id"]))
    return automatic + result


def ai_decisions(settings: Settings, items: list[dict], feeds: list[dict], valid_codes: set[str], now: datetime,
                 state: State, chat=None) -> tuple[dict[str, dict], dict | None]:
    """Ask the AI about headlines it has not seen yet. Returns (all remembered decisions, report)."""
    decisions = state.load("ai_items.json", {})
    recent = sorted(filter_recent(items, now, settings.story_window_hours), key=lambda i: i["published"])
    report = None
    if settings.llm_enabled:
        pending, queued = [], set()
        for item in recent:
            if item["id"] not in decisions and item["id"] not in queued:
                queued.add(item["id"])
                pending.append(item)
        known, seen = [], set()
        profiles: dict[str, dict] = {}
        for item in recent:
            decision = decisions.get(item["id"])
            if not (decision and decision.get("conflict")):
                continue
            ai_classify.add_to_profile(profiles.setdefault(decision["group"], ai_classify.new_profile()),
                                       decision.get("title", item["title"]), decision.get("countries", []))
            if decision["group"] not in seen:
                seen.add(decision["group"])
                known.append((decision["group"], decision.get("title", item["title"])))
        budget = state.load("ai_budget.json", {})
        today = now.strftime("%Y-%m-%d")
        used_today = int(budget.get("calls", 0)) if budget.get("day") == today else 0
        errors: list[str] = []
        stats: dict = {}
        used = 0
        found: dict[str, dict] = {}
        if pending:
            found, used, errors = ai_classify.classify(
                settings, pending, {f["id"]: f for f in feeds}, known, valid_codes,
                settings.max_classify_calls_per_day - used_today,
                chat or (lambda cfg, system, user: chat_json(cfg, system, user, model=cfg.model_for("classify"), temperature=0.0,
                                                             retries=2, timeout=cfg.classify_call_timeout)),
                profiles, stats)
            decisions.update(found)
            state.save("ai_budget.json", {"day": today, "calls": used_today + used})
        # Second look at large stories that may be one event (see ai_classify.merge_candidates).
        joined = 0
        memo = state.load("ai_merges.json", {})
        asked = memo.get("asked") if isinstance(memo.get("asked"), dict) else {}
        groups: dict[str, list[dict]] = {}
        for item in recent:
            decision = decisions.get(item["id"])
            if decision and decision.get("conflict"):
                groups.setdefault(decision["group"], []).append({**decision, "title": decision.get("title", item["title"]), "id": item["id"]})
        pairs = ai_classify.merge_candidates(groups, asked)
        if pairs and used_today + used < settings.max_classify_calls_per_day:
            used += 1
            try:
                ask = chat or (lambda cfg, system, user: chat_json(cfg, system, user, model=cfg.model_for("classify"), temperature=0.0,
                                                                   retries=2, timeout=cfg.classify_call_timeout))
                answers = ai_classify.ask_same_event(settings, pairs, groups, ask)
            except ai_classify.LLMError as exc:
                answers = {}
                errors.append(f"second look: {exc}")
            asked.update(answers)
            moved: dict[str, str] = {}  # dropped story -> story it joined
            for larger, smaller in pairs:
                if answers.get(ai_classify.pair_key(larger, smaller)):
                    keep = moved.get(larger, larger)
                    if moved.get(smaller, smaller) == keep:
                        continue
                    for report_row in groups[smaller]:
                        decisions[report_row["id"]]["group"] = keep
                    moved[smaller] = keep
                    joined += 1
            live_groups = {d["group"] for d in decisions.values() if d.get("conflict")}
            asked = {key: value for key, value in asked.items() if all(part in live_groups for part in key.split("|"))}
            state.save("ai_merges.json", {"asked": asked})
            state.save("ai_budget.json", {"day": today, "calls": used_today + used})
        report = {"sent": len(pending), "calls": used, "calls_today": used_today + used, "errors": errors,
                  "answered": len(found) if pending else 0,
                  "merges": stats.get("merges", 0), "merges_rejected": stats.get("merges_rejected", 0),
                  "stories_compared": len(pairs), "stories_joined": joined}
    live = {item["id"] for item in recent}
    decisions = {key: value for key, value in decisions.items() if key in live}  # forget aged-out headlines
    state.save("ai_items.json", decisions)
    return decisions, report


def stage_news(settings: Settings, fixtures: Path | None, now: datetime, state: State, chat=None, title_chat=None, social_getter=None) -> dict:
    feeds = load_feeds(settings.feeds_file)
    failures: list[dict] = []
    unchanged: list[str] = []  # feeds that answered "nothing new" to a conditional request
    if fixtures:
        items = []
        for feed in feeds:
            file = fixtures / f"{feed['id']}.xml"
            if file.exists():
                items.extend(parse_feed(file.read_bytes(), feed))
    else:
        cache = state.load("feeds.json", {})
        items, failures = fetch_all(feeds, settings.http_timeout, cache, unchanged=unchanged)
        state.save("feeds.json", cache)
    # Posts of the listed Bluesky accounts. Only posts with a word of the conflict vocabulary go
    # on: a newsroom's account also posts sport and business, and each post costs the AI a look.
    accounts = social_mod.load_accounts(settings.social_file)
    posts: list[dict] = []
    social_failures: list[dict] = []
    if accounts and fixtures:
        for account in accounts:
            file = fixtures / "social" / f"{account['handle']}.json"
            if file.exists():
                posts.extend(social_mod.parse_posts(json.loads(file.read_text(encoding="utf-8")), account))
    elif accounts:
        memory = state.load("social.json", {})
        last = memory.get("read_at")
        if not last or (now - datetime.fromisoformat(last)).total_seconds() >= settings.social_every_minutes * 60 - 30:
            posts, social_failures = social_mod.fetch_posts(accounts, memory, budget=settings.social_time_budget_seconds, getter=social_getter or social_mod._get)
            memory["read_at"] = now.isoformat()
            state.save("social.json", memory)
        else:  # between two readings the posts read last time stand
            posts = [item for account in accounts for item in memory.get("posts", {}).get(account["id"], [])]
    relevant = [post for post in posts if is_conflict(post) and social_mod.is_report(post["title"])]
    items = items + relevant
    everyone = feeds + accounts  # every source a story can name
    # A feed item without a date gets the time we first saw it, remembered across runs,
    # so it ages out like everything else instead of looking new forever.
    first_seen = state.load("first_seen.json", {})
    current: dict[str, str] = {}
    dated = []
    for item in items:
        if not item.get("published"):
            stamp = first_seen.get(item["id"], now.isoformat())
            current[item["id"]] = stamp
            item = {**item, "published": stamp}
        dated.append(item)
    items = dated
    state.save("first_seen.json", current)
    previous = read_json(settings.out_dir / "alerts.json", {"alerts": []})
    known_alerts = {a.get("story_id") for a in previous.get("alerts", [])} if isinstance(previous, dict) else set()
    gazetteer = Gazetteer(settings.countries_file)
    decisions, ai_report = ai_decisions(settings, items, everyone, set(gazetteer.countries), now, state, chat)
    held: list[str] = []
    stories = build_stories(items, everyone, gazetteer, settings, now, decisions, held)
    lead = arrival_lead(items, decisions, {a["id"] for a in accounts}, state, now)
    # Headlines in the other languages, for reading and for the spoken alerts.
    title_memory = state.load("titles.json", {})
    title_budget = state.load("title_budget.json", {})
    title_report = titles_mod.translate(settings, stories, title_memory, title_budget, now, chat=title_chat or chat_json)
    state.save("titles.json", title_memory)
    state.save("title_budget.json", title_budget)
    registry = json.loads(settings.conflicts_file.read_text(encoding="utf-8"))["conflicts"]
    cutoff = (now - timedelta(hours=settings.alert_window_hours)).isoformat()
    alerts = [
        {"story_id": s["id"], "title": s["title"], "lang": s.get("lang", "en"), "titles": s.get("titles", {}), "time": s["updated"],
         "credibility": s["credibility"]["score"], "countries": s["countries"],
         # "Reported by N outlets" is said of newsrooms only.
         "outlets": 0 if s.get("unverified") else len(s["sources"]), **({"unverified": True} if s.get("unverified") else {})}
        for s in stories
        if s["priority"] == "high" and s["updated"] >= cutoff
    ]
    countries = {
        c["code"]: {"lat": c["lat"], "lon": c["lon"], "n3": c.get("n3", ""), "names": c["names"]}
        for c in gazetteer.countries.values()
        if any(c["code"] in s["countries"] for s in stories) or any(c["code"] in r.get("countries", []) for r in registry)
    }
    auto_memory = state.load("auto_conflicts.json", {})
    # The conflict list is made from what newsrooms report, not from unverified posts.
    conflicts = build_conflicts(registry, [s for s in stories if not s.get("unverified")], gazetteer.countries, settings, auto_memory, now,
                                owners={source["id"]: source.get("owner") or source["id"] for source in everyone})
    state.save("auto_conflicts.json", auto_memory)
    for entry in conflicts:  # the map needs the position of every country in the list
        for code in entry.get("countries", []):
            if code not in countries and code in gazetteer.countries:
                c = gazetteer.countries[code]
                countries[code] = {"lat": c["lat"], "lon": c["lon"], "n3": c.get("n3", ""), "names": c["names"]}
    # How many news sources answered this time. With none, the stories below are the remembered
    # ones and the app says that collection is interrupted.
    reached = len(feeds) - len(failures)
    # The publisher's own short description helps the briefing writer but is the publisher's text:
    # it stays in the working folder. The public file carries headline, link and outlet only.
    state.save("summaries.json", {s["id"]: s.pop("summary", "") for s in stories})
    write_json(settings.out_dir / "stories.json", {"generated_at": now.isoformat(), "sources_total": len(feeds),
                                                   "sources_reached": reached, "stories": stories, "countries": countries})
    write_json(settings.out_dir / "conflicts.json", {"generated_at": now.isoformat(), "conflicts": conflicts,
                                                     "shapes": intensity_mod.shapes_for(conflicts)})
    # Spoken alerts: name the sound files that exist; the speech stage makes the missing ones.
    voices = speech_mod.usable(speech_mod.load_voices(settings.tts_file), settings)
    with state.publishing():
        # Notices (a conflict that rose a level here; steps of governments and market moves from the
        # other stages) are published with the breaking reports and spoken like them.
        levels_before = state.load("intensity_levels.json", {})
        said = notices_mod.remember(state, notices_mod.intensity_rises(conflicts, levels_before, now), now)
        state.save("intensity_levels.json", levels_before)
        published = sorted(alerts + said, key=lambda a: a["time"], reverse=True)
        unspoken = speech_mod.attach(settings.out_dir, published, voices) if voices else []
        untried = speech_mod.test_jobs(settings.out_dir, voices, settings.speech_welcome)
        write_json(settings.out_dir / "alerts.json", {"generated_at": now.isoformat(), "voices": speech_mod.listing(voices, settings.out_dir), "alerts": published})
        unread = speech_mod.worth_trying(publish_listen(settings, voices, now)[1], state.load("speech.json", {}))
    if (unspoken or untried or unread) and state.folder:
        state.folder.mkdir(parents=True, exist_ok=True)
        (state.folder / "speech.request").write_text(now.isoformat(), encoding="utf-8")
    # Breaking news asks for an extra briefing, at most once per cooldown period.
    requested = False
    fresh = [a for a in alerts if a["story_id"] not in known_alerts]
    if fresh and state.folder:
        last = state.load("briefing.json", {}).get("last_at")
        waited = (now - datetime.fromisoformat(last)).total_seconds() / 60 if last else None
        if waited is None or waited >= settings.breaking_cooldown_minutes:
            state.folder.mkdir(parents=True, exist_ok=True)
            (state.folder / "briefing.request").write_text(now.isoformat(), encoding="utf-8")
            requested = True
    per_feed = {feed["id"]: 0 for feed in feeds}
    for item in items:
        per_feed[item["source_id"]] = per_feed.get(item["source_id"], 0) + 1
    return {"stories": len(stories), "alerts": len(alerts), "new_alerts": len(fresh), "briefing_requested": requested,
            "failed_feeds": failures, "feeds": len(feeds), "outage": bool(feeds) and reached == 0, "titles": title_report, "unchanged_feeds": unchanged, "feed_items": per_feed, "ai": ai_report,
            "by_ai": sum(1 for s in stories if s["classified_by"] == "ai"),
            "by_rule": sum(1 for s in stories if s["classified_by"] == "rule"),
            "speech": {"voices": [v.id for v in voices], "files_missing": len(unspoken), "readings_missing": len(unread)},
            "social": {"accounts": len(accounts), "posts": len(posts), "with_conflict_words": len(relevant), "failed": social_failures,
                       "unverified_shown": sum(1 for s in stories if s.get("unverified")), "unverified_held": len(held),
                       "held": held[:8],  # the report stays in the working folder: for whoever runs the server
                       "lead": lead}}


def arrival_lead(items: list[dict], decisions: dict[str, dict], account_ids: set[str], state: State, now: datetime) -> dict:
    """Which arrives first here, a feed's report or a post? Remembers for every story when this
    server first saw a feed report of it and when it first saw a post, and returns the count of
    stories that have both, how often the post was first, and the median lead of the post in
    minutes (negative: the post came later). Measured by arrival here, not by the time the
    publisher wrote on the item, so that the answer is about what a reader of Renbode gets."""
    seen = state.load("arrivals.json", {})
    stamp = now.isoformat()
    live = set()
    for item in items:
        decision = decisions.get(item["id"])
        if not decision or not decision.get("conflict"):
            continue
        group = decision["group"]
        live.add(group)
        kind = "post" if item["source_id"] in account_ids else "feed"
        seen.setdefault(group, {}).setdefault(kind, stamp)
    seen = {group: times for group, times in seen.items() if group in live}
    state.save("arrivals.json", seen)
    # A story both kinds had when it was first seen says nothing about who was first.
    leads = sorted(round((datetime.fromisoformat(t["feed"]) - datetime.fromisoformat(t["post"])).total_seconds() / 60)
                   for t in seen.values() if "feed" in t and "post" in t and t["feed"] != t["post"])
    return {"stories_with_both": len(leads), "post_first": sum(1 for m in leads if m > 0),
            "median_minutes": leads[len(leads) // 2] if leads else None}


# What "the outside world did not answer" looks like: no network, a timeout, a server error,
# or a reply that is not the expected data. None of these is a fault of this program.
OUTAGE_ERRORS = (urllib.error.URLError, TimeoutError, ConnectionError, socket.timeout, http.client.HTTPException)


def outage_text(exc: BaseException) -> str:
    return f"{type(exc).__name__}: {exc}"[:200]


def stage_aircraft(settings: Settings, fixtures: Path | None, now: datetime, state: State, getter=None) -> dict:
    note = "Only aircraft that broadcast their position appear. An empty sky proves nothing."
    if fixtures:
        payload = read_json(fixtures / "adsb_mil.json", {"ac": []})
        snap = {"generated_at": now.isoformat(), "attribution": aircraft_mod.ATTRIBUTION, "note": note,
                "aircraft": aircraft_mod.parse(payload)}  # type: ignore[arg-type]
    else:
        memo = state.load("aircraft_outage.json", {})
        if memo.get("wait_until", "") > now.isoformat():
            # The source said "too many requests": it is left alone until the wait is over.
            return {"outage": f"waiting until {memo['wait_until'][:16]} after HTTP 429", "outage_since": memo.get("since"), "aircraft": None, "waiting": True}
        try:
            snap = (getter or aircraft_mod.snapshot)(min(settings.http_timeout, 15))
        except (*OUTAGE_ERRORS, ValueError) as exc:
            # The source or the network is down. The last snapshot stays where it is; the app
            # sees its age and says the signal is lost. This is recorded, not treated as a failure.
            since = memo.get("since") or now.isoformat()
            kept = {"since": since, "runs": int(memo.get("runs", 0)) + 1}
            if isinstance(exc, urllib.error.HTTPError) and exc.code == 429:
                # Asking again every minute keeps a rate limit alive. Wait as long as the source
                # says, else twice as long after every refusal: 2, 4, 8 ... minutes, an hour at most.
                refused = int(memo.get("refused", 0)) + 1
                try:
                    asked_for = float(exc.headers.get("Retry-After", "")) / 60
                except (TypeError, ValueError, AttributeError):
                    asked_for = 0.0
                minutes = min(60.0, max(asked_for, 2.0 ** min(refused, 6)))
                kept.update({"refused": refused, "wait_until": (now + timedelta(minutes=minutes)).isoformat()})
            state.save("aircraft_outage.json", kept)
            return {"outage": outage_text(exc), "outage_since": since, "aircraft": None}
    state.save("aircraft_outage.json", {})
    tracks = state.load("aircraft_tracks.json", {})
    aircraft_mod.add_tracks(snap["aircraft"], tracks, now)
    state.save("aircraft_tracks.json", tracks)
    write_json(settings.out_dir / "aircraft.json", snap)
    return {"aircraft": len(snap["aircraft"]), "received": snap.get("received")}


def stage_briefing(settings: Settings, fixtures: Path | None, now: datetime, state: State) -> dict:
    stories = read_json(settings.out_dir / "stories.json", {"stories": []})["stories"]  # type: ignore[index]
    stories = [story for story in stories if not story.get("unverified")]  # a briefing rests on what newsrooms report
    notes = state.load("summaries.json", {})
    for story in stories:
        story["summary"] = str(notes.get(story["id"], ""))
    memo = state.load("briefing.json", {})
    signature = hashlib.sha1(" ".join(s["id"] for s in briefing_mod.rank(stories)[:25]).encode()).hexdigest()
    today = now.strftime("%Y-%m-%d")
    used = int(memo.get("count", 0)) if memo.get("day") == today else 0
    if state.folder:
        (state.folder / "briefing.request").unlink(missing_ok=True)
    if settings.llm_enabled and state.folder and (settings.out_dir / "briefing.json").exists():
        # AI calls are the scarce resource: skip when nothing changed or the daily budget is spent.
        if memo.get("signature") == signature:
            return {"skipped": "top stories unchanged", "used_today": used}
        if used >= settings.max_briefings_per_day:
            return {"skipped": "daily AI budget reached", "used_today": used}
    brief = briefing_mod.build(settings, stories, now)
    if settings.llm_enabled:
        used += 1
    state.save("briefing.json", {"day": today, "count": used, "last_at": now.isoformat(), "signature": signature})
    sample_file = fixtures / "briefing_sample.json" if fixtures else None
    if settings.sample and sample_file and sample_file.exists():
        brief["texts"] = json.loads(sample_file.read_text(encoding="utf-8"))
    engines = tts.load_engines(settings.tts_file)
    audio_dir = settings.out_dir / "audio"
    stem = f"briefing-{brief['id']}"
    for code, doc in brief["texts"].items():
        name = tts.synthesize(engines, code, briefing_mod.spoken_text(doc), audio_dir, stem)
        if name:
            brief["audio"][code] = f"audio/{name}"
    tts.prune(audio_dir, stem)
    errors = brief.pop("errors")  # error text belongs in the run report, not in a public file
    write_json(settings.out_dir / "briefing.json", brief)
    # A new briefing is read aloud by the server's voices: ask the speech stage for the files.
    voices = speech_mod.usable(speech_mod.load_voices(settings.tts_file), settings)
    if voices and state.folder:
        with state.publishing():
            unread = speech_mod.worth_trying(publish_listen(settings, voices, now)[1], state.load("speech.json", {}))
        if unread:
            (state.folder / "speech.request").write_text(now.isoformat(), encoding="utf-8")
    return {"languages": sorted(brief["texts"]), "audio": sorted(brief["audio"]), "ai": brief["ai_generated"],
            "model": brief["model"], "model_translate": brief.get("model_translate"),
            "errors": errors, "used_today": used}


def stage_advisories(settings: Settings, fixtures: Path | None, now: datetime, state: State, fetch=None) -> dict:
    """What four governments advise about other countries and did about their own staff there
    (advisories.py). Writes advisories.json; what each said last time is kept in the working
    folder, so that a change can be told from the starting point."""
    gazetteer = Gazetteer(settings.countries_file)
    exact = {" ".join(country["names"]["en"].lower().split()): code for code, country in gazetteer.countries.items()}

    def code_of(name: str) -> str | None:
        plain = " ".join(re.sub(r"\([^)]*\)", " ", name).lower().split())
        return exact.get(plain) or next(iter(gazetteer.find(name)), None)

    if fetch is None and fixtures:
        folder = fixtures / "advisories"
        files = {advisories_mod.US_FEED: "us.xml", advisories_mod.DE_LIST: "de.json", advisories_mod.CA_LIST: "ca.json",
                 advisories_mod.GB_INDEX: "gb-index.json", advisories_mod.GB_ATOM: "gb.atom"}

        def fetch(url: str) -> bytes:
            name = files.get(url) or "gb-" + url.rsplit("/", 1)[-1] + ".json"
            return (folder / name).read_bytes()
    memory = state.load("advisories.json", {})
    before = json.loads(json.dumps(memory.get("gov", {})))
    errors = advisories_mod.read_all(memory, code_of, now, fetch or advisories_mod.get)
    events = advisories_mod.note_changes(before, memory.get("gov", {}), memory.setdefault("events", []), now)
    state.save("advisories.json", memory)
    doc = advisories_mod.publish(memory.get("gov", {}), events, gazetteer.countries, errors, now)
    write_json(settings.out_dir / "advisories.json", doc)
    just_now = [event for event in memory.get("events", []) if event.get("time") == now.isoformat()]
    noticed = publish_notices(settings, state, now, notices_mod.sign_events(just_now, doc.get("governments", {}), now))
    return {"notices": noticed, "governments": {gov: len(memory.get("gov", {}).get(gov, {})) for gov in advisories_mod.GOVERNMENTS},
            "errors": errors, "listed": len(doc["countries"]), "events": len(doc["events"])}


def publish_notices(settings: Settings, state: State, now: datetime, new: list[dict]) -> int:
    """Puts notices made outside the news stage into alerts.json and asks for their sound files.
    Returns how many of them were new."""
    if not new:
        return 0
    voices = speech_mod.usable(speech_mod.load_voices(settings.tts_file), settings)
    with state.publishing():
        before = {item.get("story_id") for item in state.load("notices.json", {}).get("items", [])}
        said = notices_mod.remember(state, new, now)
        added = sum(1 for item in said if item["story_id"] not in before)
        path = settings.out_dir / "alerts.json"
        doc = read_json(path, {"alerts": []})
        doc = doc if isinstance(doc, dict) else {"alerts": []}
        reports = [alert for alert in doc.get("alerts", []) if not alert.get("kind")]
        published = sorted(reports + said, key=lambda alert: alert.get("time", ""), reverse=True)
        unspoken = speech_mod.attach(settings.out_dir, published, voices) if voices else []
        write_json(path, {**doc, "generated_at": now.isoformat(), "voices": speech_mod.listing(voices, settings.out_dir), "alerts": published})
    if unspoken and state.folder:
        state.folder.mkdir(parents=True, exist_ok=True)
        (state.folder / "speech.request").write_text(now.isoformat(), encoding="utf-8")
    return added


def stage_markets(settings: Settings, fixtures: Path | None, now: datetime, state: State, fetch=None) -> dict:
    """Daily market figures (markets.py). Writes markets.json. The keys never reach a report."""
    fred_key, eia_key, ecos_key = settings.fred_key, settings.eia_key, settings.ecos_key
    if fetch is None and fixtures:
        folder = fixtures / "markets"
        fred_key = eia_key = ecos_key = "fixture"

        def fetch(url: str, params=None) -> bytes:
            if url == markets_mod.FRED_URL:
                return (folder / f"fred-{dict(params)['series_id']}.json").read_bytes()
            if url.startswith(markets_mod.ECOS_URL):
                return (folder / f"ecos-{url.rsplit('/', 1)[1]}.json").read_bytes()
            if url in (markets_mod.NBP_GOLD, markets_mod.NBP_USD):
                return (folder / ("nbp-gold.json" if url == markets_mod.NBP_GOLD else "nbp-usd.json")).read_bytes()
            return (folder / {markets_mod.EIA_OIL: "eia-oil.json", markets_mod.EIA_GAS: "eia-gas.json", markets_mod.ECB_URL: "ecb.xml"}[url]).read_bytes()
    items, errors = markets_mod.read_all(fred_key, eia_key, fetch or markets_mod.get, ecos_key=ecos_key, today=now.date())
    remembered = state.load("markets.json", {})
    doc = markets_mod.publish(items, remembered, errors, now.isoformat())
    state.save("markets.json", remembered)
    write_json(settings.out_dir / "markets.json", doc)
    noticed = publish_notices(settings, state, now, notices_mod.market_moves(items, now))
    return {"read": len(items), "shown": sum(len(group["items"]) for group in doc["groups"]), "errors": errors, "notices": noticed}


def publish_listen(settings: Settings, voices: list, now: datetime) -> tuple[dict, list]:
    """Writes listen.json (what can be heard on request, as far as the files exist) and returns it
    with the files still to be made. Any stage may call it: it only looks at what is published."""
    doc, missing = speech_mod.reading(settings.out_dir, voices, speech_mod.load_listen(settings.tts_file))
    path = settings.out_dir / "listen.json"
    before = read_json(path, {})
    if not isinstance(before, dict) or {key: before.get(key) for key in ("briefing", "stories")} != doc:
        write_json(path, {"generated_at": now.isoformat(), **doc})
    return doc, missing


def stage_speech(settings: Settings, fixtures: Path | None, now: datetime, state: State, clock=time.monotonic, **hooks) -> dict:
    """Makes the sound files of the current alerts that are still missing and writes their names
    into alerts.json. Started by the news stage through state/speech.request.

    Two rounds: first every voice's first language (so the main language is there as early as
    possible), then all the rest. The list is published after each round."""
    request = state.folder / "speech.request" if state.folder else None
    voices = speech_mod.usable(speech_mod.load_voices(settings.tts_file), settings)
    path = settings.out_dir / "alerts.json"
    report: dict = {"voices": [v.id for v in voices], "made": 0, "left": 0, "errors": []}

    def current() -> tuple[dict, list]:
        with state.publishing():
            doc = read_json(path, {})
            if not isinstance(doc, dict) or not isinstance(doc.get("alerts"), list):
                return {}, []
            # Alerts first; the sentences for trying a voice are made once and can wait behind them;
            # last comes what is only heard when somebody asks for it.
            return doc, speech_mod.worth_trying(speech_mod.attach(settings.out_dir, doc["alerts"], voices) + speech_mod.test_jobs(settings.out_dir, voices, settings.speech_welcome)
                                                + publish_listen(settings, voices, now)[1], memory)

    def publish() -> list:
        # The news stage may have written a newer list meanwhile: name the files in what is there
        # now, and let nobody write between this reading and this writing.
        with state.publishing():
            doc = read_json(path, {})
            if not isinstance(doc, dict) or not isinstance(doc.get("alerts"), list):
                return []
            before = json.dumps(doc, sort_keys=True)
            missing = speech_mod.attach(settings.out_dir, doc["alerts"], voices)
            doc["voices"] = speech_mod.listing(voices, settings.out_dir)
            if json.dumps(doc, sort_keys=True) != before:
                write_json(path, doc)
            return missing + speech_mod.test_jobs(settings.out_dir, voices, settings.speech_welcome) + publish_listen(settings, voices, now)[1]

    if not voices:
        if request:
            request.unlink(missing_ok=True)
        return report
    memory = state.load("speech.json", {})
    started = clock()
    for round_number in (1, 2):
        doc, jobs = current()
        if not jobs:
            break
        batch = [job for job in jobs if job.lang == job.voice.languages[0]] if round_number == 1 else jobs
        if not batch:
            continue
        remaining = settings.speech_time_budget_seconds - (clock() - started)
        result = speech_mod.make(settings, batch, memory, now, clock=clock, budget=remaining, **hooks)
        report["made"] += result["made"]
        report["errors"] += result["errors"]
        state.save("speech.json", memory)
        publish()
        if result["errors"] and not result["made"]:
            break  # an engine that does not work: do not try the long list with it
    missing = publish()
    with state.publishing():
        doc = read_json(path, {})
        if isinstance(doc, dict) and isinstance(doc.get("alerts"), list):
            report["removed"] = speech_mod.prune(settings.out_dir, doc["alerts"], voices=voices, listen=publish_listen(settings, voices, now)[0])
    report["left"] = speech_mod.waiting(missing, memory, now)
    report["seconds"] = round(clock() - started, 1)
    report["speech_model_calls_today"] = dict(memory.get("calls", {}))
    # Ask for another run only when this one got somewhere; otherwise the next news run asks again.
    if request and not (report["made"] and report["left"]):
        request.unlink(missing_ok=True)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="renbode_pipeline")
    parser.add_argument("stage", choices=["news", "aircraft", "briefing", "speech", "advisories", "markets", "all"])
    parser.add_argument("--out", required=True, type=Path, help="folder the web app reads (…/data)")
    parser.add_argument("--fixtures", type=Path, help="read saved files instead of the network")
    parser.add_argument("--sample", action="store_true", help="mark output as placeholder data")
    parser.add_argument("--state", type=Path, help="working folder that is NOT served to the web (default: <out>/../state)")
    args = parser.parse_args(argv)

    # Fixture runs remember nothing unless a state folder is named, so tests stay isolated.
    state_dir = args.state or (None if args.fixtures else args.out.resolve().parent / "state")
    settings = Settings(out_dir=args.out, sample=args.sample, state_dir=state_dir)
    state = State(state_dir)
    now = datetime.now(timezone.utc)
    report: dict[str, object] = {}
    stages = ["news", "aircraft", "briefing", "advisories", "markets"] if args.stage == "all" else [args.stage]
    failed = False
    for stage in stages:
        try:
            report[stage] = {"news": stage_news, "aircraft": stage_aircraft, "briefing": stage_briefing,
                             "speech": stage_speech, "advisories": stage_advisories, "markets": stage_markets}[stage](settings, args.fixtures, now, state)
        except OUTAGE_ERRORS as exc:  # the outside world did not answer: recorded, not a failure
            report[stage] = {"outage": outage_text(exc)}
        except Exception as exc:  # one stage failing must not erase the others' output
            failed = True
            report[stage] = {"error": f"{type(exc).__name__}: {exc}"}

    # meta.json is public and identical from every stage, so stages running at the same time
    # cannot overwrite each other's news. Each data file carries its own generated_at.
    write_json(settings.out_dir / "meta.json", {"app": "Renbode", "sample": settings.sample,
                                                "languages": LANGUAGES, "attribution": ATTRIBUTION})
    # Run reports can contain error text and paths: they stay out of the web folder.
    for stage in stages:
        state.save(f"last_report.{stage}.json", {"at": now.isoformat(), "report": report[stage]})
    print(json.dumps(report, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
