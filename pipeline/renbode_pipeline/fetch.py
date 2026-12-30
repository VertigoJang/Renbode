# SPDX-License-Identifier: AGPL-3.0-only
"""Download RSS/Atom feeds and turn them into plain item dicts (standard library only)."""
from __future__ import annotations

import hashlib
import html
import json
import re
import urllib.error
import urllib.request
import xml.etree.ElementTree as ET
import zlib
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path

from .config import USER_AGENT

_TAG = re.compile(r"<[^>]+>")
_ELEMENT = re.compile(rb"<[A-Za-z_]")
_WS = re.compile(r"\s+")


MAX_BODY = 8_000_000


def read_body(resp) -> bytes:
    """Read a response, unpacking gzip. Some servers compress even when not asked to, and a
    compressed body looks like broken XML. The unpacked size is capped as well."""
    raw = resp.read(MAX_BODY)
    encoding = (resp.headers.get("Content-Encoding") or "").lower()
    if "gzip" in encoding or raw[:2] == b"\x1f\x8b":
        unpacker = zlib.decompressobj(wbits=31)
        try:
            return unpacker.decompress(raw, MAX_BODY)
        except zlib.error as exc:
            raise ValueError(f"bad gzip body: {exc}") from exc
    return raw


def http_get(url: str, timeout: int = 20, accept: str = "*/*") -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": accept, "Accept-Encoding": "gzip"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed http/https feeds)
        return read_body(resp)


def http_get_conditional(url: str, timeout: int, etag: str | None, last_modified: str | None):
    """Ask only for changes. Returns (changed, body, etag, last_modified)."""
    headers = {
        "User-Agent": USER_AGENT,
        "Accept": "application/rss+xml, application/atom+xml, application/xml",
        "Accept-Encoding": "gzip",
    }
    if etag:
        headers["If-None-Match"] = etag
    if last_modified:
        headers["If-Modified-Since"] = last_modified
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310 (fixed http/https feeds)
            return True, read_body(resp), resp.headers.get("ETag"), resp.headers.get("Last-Modified")
    except urllib.error.HTTPError as exc:
        if exc.code == 304:
            return False, b"", etag, last_modified
        raise


def clean_text(value: str | None, limit: int = 400) -> str:
    text = html.unescape(_TAG.sub(" ", value or ""))
    text = _WS.sub(" ", text).strip()
    return text[:limit]


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    value = value.strip()
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def parse_feed(xml_bytes: bytes, source: dict) -> list[dict]:
    """Parse RSS 2.0, RDF/RSS 1.0 or Atom. Items without a title or link are dropped."""
    # A document type may only stand before the first element, however much comes before it.
    first = _ELEMENT.search(xml_bytes)
    head = xml_bytes[: first.start() if first else len(xml_bytes)].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in head:
        raise ValueError("feed declares a DOCTYPE/ENTITY; refused")
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError as exc:
        # The first bytes tell a blocked page, an empty reply and packed data apart.
        raise ValueError(f"not a feed ({exc}); {len(xml_bytes)} bytes, starts {xml_bytes[:24]!r}") from exc
    items: list[dict] = []
    for node in root.iter():
        if _local(node.tag) not in ("item", "entry"):
            continue
        fields: dict[str, str] = {}
        for child in node:
            name = _local(child.tag)
            if name == "link":
                href = child.attrib.get("href")
                rel = child.attrib.get("rel", "alternate")
                if href and rel == "alternate":
                    fields.setdefault("link", href)
                elif child.text:
                    fields.setdefault("link", child.text.strip())
            elif name in ("title", "description", "summary", "pubdate", "published", "updated", "date"):
                if child.text and name not in fields:
                    fields[name] = child.text
        title = clean_text(fields.get("title"), 300)
        link = (fields.get("link") or "").strip()
        if not title or not link.startswith(("http://", "https://")):
            continue
        published = _parse_date(
            fields.get("pubdate") or fields.get("published") or fields.get("updated") or fields.get("date")
        )
        items.append(
            {
                "id": hashlib.sha1(link.encode("utf-8")).hexdigest()[:16],
                "title": title,
                "summary": clean_text(fields.get("description") or fields.get("summary")),
                "url": link,
                "published": published.isoformat() if published else None,
                "source_id": source["id"],
            }
        )
    return items


def load_feeds(path: Path) -> list[dict]:
    return json.loads(path.read_text(encoding="utf-8"))["feeds"]


def fetch_all(feeds: list[dict], timeout: int = 20, cache: dict | None = None, getter=http_get_conditional,
              unchanged: list[str] | None = None) -> tuple[list[dict], list[dict]]:
    """Returns (items, failures). One broken feed never stops the run.

    `cache` remembers each feed's validators and last items. An unchanged feed answers
    "304 Not Modified" with no body, and its remembered items are reused. A feed that fails
    also falls back to its remembered items, so one bad minute does not empty the app.
    """
    cache = cache if cache is not None else {}
    items: list[dict] = []
    failures: list[dict] = []
    for feed in feeds:
        entry = cache.get(feed["id"]) or {}
        if entry.get("url") != feed["url"]:
            entry = {}
        try:
            changed, raw, etag, modified = getter(feed["url"], timeout, entry.get("etag"), entry.get("last_modified"))
            if changed:
                entry = {"url": feed["url"], "etag": etag, "last_modified": modified, "items": parse_feed(raw, feed)}
                cache[feed["id"]] = entry
            elif unchanged is not None:
                unchanged.append(feed["id"])
        except Exception as exc:  # network, HTTP and XML errors are all "feed failed"
            failures.append({"source_id": feed["id"], "error": f"{type(exc).__name__}: {exc}"[:200]})
        items.extend(entry.get("items", []))
    return items, failures
