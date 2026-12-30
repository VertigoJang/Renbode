# SPDX-License-Identifier: AGPL-3.0-only
"""Posts of chosen Bluesky accounts, as a faster layer under the news feeds.

Bluesky's public reading service needs no account and no key; it is asked only for the newest
posts of the accounts listed in data/social.json. Nothing is searched and nothing is collected
beyond that list. A post becomes an item like a feed's headline: its text, its address, its
time and who wrote it.

Two kinds of account:
  publisher  a news organisation or an official body speaking for itself. It counts like the
             organisation's feed (same owner: the feed and the account are one voice).
  observer   a reporter, an analyst or a monitoring group. What only observers say is shown as
             unverified, and only when enough of them say it (see credibility.py).
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from .config import DATA_DIR, USER_AGENT

API = "https://public.api.bsky.app/xrpc/"
HANDLE = re.compile(r"^(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{0,61}$")
KINDS = ("publisher", "observer")
TYPES = ("wire", "official", "independent", "public_or_state_funded", "state_media")
MAX_TEXT = 280
POSTS_PER_ACCOUNT = 15
# A link inside a post says nothing by itself (the post's own address is kept beside it).
_LINK = re.compile(r"(?:https?://|www\.)\S+|\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.[a-z]{2,}/\S*", re.IGNORECASE)
# What a newsroom's account posts beside reports: these never say what happened.
_NOT_A_REPORT = re.compile(
    r"\b(?:cartoons?|podcasts?|newsletters?|quiz|crossword|editorial|opinion|op-ed|column|explainer|photo essay|in pictures|"
    r"interview with|in an interview|book review|review:|long read|subscribe|sign up|listen to|listen:|watch:|watch live|live blog|"
    r"what we know|what to know|fact check|analysis:|comment:)", re.IGNORECASE)


def is_report(text: str) -> bool:
    """False for what is plainly not a report of an event (a cartoon, a podcast, an interview…)."""
    return not _NOT_A_REPORT.search(text)


def load_accounts(path: Path) -> list[dict]:
    """The accounts as sources, in the shape the feeds have (id, name, tier, type, owner).
    An entry that is not understood is left out rather than guessed at."""
    try:
        entries = json.loads(path.read_text(encoding="utf-8")).get("accounts", [])
    except (OSError, ValueError, AttributeError):
        return []
    found, seen = [], set()
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        handle = str(entry.get("handle", "")).strip().lower().lstrip("@")
        kind = entry.get("kind")
        if not HANDLE.match(handle) or kind not in KINDS or handle in seen or entry.get("off"):
            continue
        seen.add(handle)
        name = " ".join(str(entry.get("name") or handle).split())[:60]
        tier = entry.get("tier")
        found.append({
            "id": f"bsky:{handle}",
            "handle": handle,
            "name": f"{name} (Bluesky)",
            "tier": tier if tier in (1, 2, 3, 4) else 3,
            # An observer is never weighed like a newsroom, whatever the entry says.
            "type": (entry.get("type") if entry.get("type") in TYPES else "independent") if kind == "publisher" else "observer",
            "owner": " ".join(str(entry.get("owner") or name).split())[:80],
            "social": "bluesky",
            "langs": [code for code in entry.get("langs", ["en"]) if isinstance(code, str)] or ["en"],
        })
    return found


def _get(method: str, params: dict[str, str], timeout: float) -> dict:
    request = urllib.request.Request(API + method + "?" + urllib.parse.urlencode(params),
                                     headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    with urllib.request.urlopen(request, timeout=timeout) as reply:  # noqa: S310 (fixed https address)
        data = json.loads(reply.read(2_000_000))
    if not isinstance(data, dict):
        raise ValueError("unexpected answer")
    return data


def _when(text: object) -> datetime | None:
    try:
        stamp = datetime.fromisoformat(str(text).replace("Z", "+00:00"))
    except ValueError:
        return None
    return stamp if stamp.tzinfo else stamp.replace(tzinfo=timezone.utc)


def parse_posts(answer: dict, account: dict) -> list[dict]:
    """The account's own new posts as items. Left out: reposts and replies (somebody else's words,
    or half a conversation), posts in other languages than the account is read in, and posts
    whose writer is not the account."""
    items = []
    for row in answer.get("feed", []) if isinstance(answer.get("feed"), list) else []:
        post = row.get("post") if isinstance(row, dict) else None
        if not isinstance(post, dict) or row.get("reason") or row.get("reply"):
            continue
        record, author = post.get("record"), post.get("author")
        if not isinstance(record, dict) or not isinstance(author, dict) or record.get("reply"):
            continue
        if str(author.get("handle", "")).lower() != account["handle"]:
            continue
        langs = record.get("langs")
        if isinstance(langs, list) and langs and not any(str(code).split("-")[0] in account["langs"] for code in langs):
            continue
        uri = str(post.get("uri", ""))
        match = re.fullmatch(r"at://[^/]+/app\.bsky\.feed\.post/([A-Za-z0-9._~-]{1,64})", uri)
        text = " ".join(_LINK.sub(" ", str(record.get("text", ""))).split()).strip(" -–—|:")
        if not text:  # a bare link card: its title says what the post is about
            external = (post.get("embed") or {}).get("external") if isinstance(post.get("embed"), dict) else None
            text = " ".join(str((external or {}).get("title", "")).split())
        if not match or len(text) < 20:
            continue
        # The writer's own clock can be wrong or set back on purpose: never later than when the
        # network first saw the post, and never much earlier.
        seen = _when(post.get("indexedAt"))
        written = _when(record.get("createdAt"))
        stamp = seen or written
        if seen and written and timedelta(0) <= seen - written <= timedelta(hours=1):
            stamp = written
        if stamp is None:
            continue
        if len(text) > MAX_TEXT:
            text = text[:MAX_TEXT].rsplit(" ", 1)[0] + "…"
        items.append({
            "id": hashlib.sha1(uri.encode("utf-8")).hexdigest()[:16],
            "title": text,
            "summary": "",
            "url": f"https://bsky.app/profile/{account['handle']}/post/{match.group(1)}",
            "published": stamp.astimezone(timezone.utc).isoformat(),
            "source_id": account["id"],
        })
    return items


def fetch_posts(accounts: list[dict], memory: dict, timeout: float = 8.0, budget: float = 40.0,
                getter=_get, clock=time.monotonic) -> tuple[list[dict], list[dict]]:
    """Asks for each account's newest posts, one request per account, for at most `budget`
    seconds. An account that could not be asked keeps the posts remembered from the last time;
    the next run starts with the accounts this one did not reach. Returns (items, failures)."""
    kept: dict = memory.setdefault("posts", {})
    for gone in set(kept) - {account["id"] for account in accounts}:
        del kept[gone]
    failures: list[dict] = []
    started = clock()
    first = int(memory.get("next", 0)) % len(accounts) if accounts else 0
    order = accounts[first:] + accounts[:first]
    reached = 0
    for account in order:
        if clock() - started > budget:
            break
        reached += 1
        try:
            answer = getter("app.bsky.feed.getAuthorFeed",
                            {"actor": account["handle"], "limit": str(POSTS_PER_ACCOUNT), "filter": "posts_no_replies"}, timeout)
            kept[account["id"]] = parse_posts(answer, account)
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError) as exc:
            failures.append({"id": account["id"], "error": f"{type(exc).__name__}: {exc}"[:160]})
    if accounts:
        memory["next"] = (first + reached) % len(accounts) if reached < len(accounts) else 0
    return [item for account in accounts for item in kept.get(account["id"], [])], failures


def check(accounts: list[dict], getter=_get, out=sys.stdout) -> int:
    """Prints what the network says about each listed account, for whoever keeps the list:
    does it exist, whose name it carries, is it marked as verified, how many follow it, and
    when it last posted. Returns how many accounts could not be read."""
    missing = 0
    for account in accounts:
        try:
            profile = getter("app.bsky.actor.getProfile", {"actor": account["handle"]}, 10)
            feed = getter("app.bsky.feed.getAuthorFeed", {"actor": account["handle"], "limit": "30", "filter": "posts_no_replies"}, 10)
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError) as exc:
            missing += 1
            print(f"MISSING  {account['handle']}: {type(exc).__name__}: {exc}"[:200], file=out)
            continue
        verification = profile.get("verification") if isinstance(profile.get("verification"), dict) else {}
        posts = parse_posts(feed, account)
        newest = max((item["published"] for item in posts), default="-")
        domain = "own-domain" if not account["handle"].endswith(".bsky.social") else "bsky.social"
        print(json.dumps({
            "handle": profile.get("handle"), "name": profile.get("displayName"), "verified": verification.get("verifiedStatus", "none"),
            "verifier": verification.get("trustedVerifierStatus", "none"), "handle_kind": domain,
            "followers": profile.get("followersCount"), "posts": profile.get("postsCount"),
            "own_posts_in_last_30": len(posts), "newest": newest[:16], "about": " ".join(str(profile.get("description", "")).split())[:110],
        }, ensure_ascii=False), file=out)
    return missing


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] != "check":
        print("usage: python -m renbode_pipeline.social check [social.json | --handles a.example,b.example]", file=sys.stderr)
        return 2
    if len(args) > 2 and args[1] == "--handles":  # accounts somebody is thinking of adding
        handles = [h.strip().lower().lstrip("@") for h in args[2].split(",") if h.strip()]
        accounts = [{"id": f"bsky:{h}", "handle": h, "langs": ["en"]} for h in handles if HANDLE.match(h)]
        print(f"{len(accounts)} handles to look at")
        check(accounts)
        return 0
    path = Path(args[1]) if len(args) > 1 else DATA_DIR / "social.json"
    accounts = load_accounts(path)
    print(f"{len(accounts)} accounts in {path}")
    return 1 if check(accounts) else 0


if __name__ == "__main__":
    sys.exit(main())
