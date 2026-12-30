# SPDX-License-Identifier: AGPL-3.0-only
"""Print a readable audit of one pipeline run. Used by the probe workflow.

Everything needed to judge a run is printed here, because the log is the only thing that
can always be read afterwards: which feeds answered, what the AI kept, dropped and grouped,
and the briefing text in every language.
"""
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])


def load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def section(title: str) -> None:
    print(f"\n== {title}")


for stage in ("news", "aircraft", "briefing"):
    section(f"report: {stage}")
    print(json.dumps(load(root / "state" / f"last_report.{stage}.json"), ensure_ascii=False, indent=1))

feeds = load(root / "state" / "feeds.json") or {}
items = {}
section("feeds")
for feed_id, entry in feeds.items():
    rows = entry.get("items", [])
    for row in rows:
        items[row["id"]] = row
    newest = max((r["published"] for r in rows if r.get("published")), default="-")
    undated = sum(1 for r in rows if not r.get("published"))
    print(f"{feed_id:18} items={len(rows):3} undated={undated:3} newest={newest}")

decisions = load(root / "state" / "ai_items.json") or {}
stories = (load(root / "data" / "stories.json") or {}).get("stories", [])
section(f"stories: {len(stories)}  (priority score level sources by countries | title)")
for s in stories:
    cred = s["credibility"]
    print(f"{s['id']} {s['priority']:6} {cred['score']:3} {cred['level']:6} src={len(s['sources'])} "
          f"{s['classified_by']:4} {','.join(s['countries']) or '-':12} | {s['title'][:110]}")

groups: dict[str, list[str]] = {}
for item_id, decision in decisions.items():
    if decision.get("conflict"):
        groups.setdefault(decision["group"], []).append(item_id)
merged = {g: members for g, members in groups.items() if len(members) > 1}
section(f"grouped stories: {len(merged)} of {len(groups)} (every report inside each group)")
for group, members in sorted(merged.items(), key=lambda pair: -len(pair[1])):
    print(f"[{group}] {len(members)} reports")
    for item_id in members:
        row = items.get(item_id, {})
        d = decisions[item_id]
        print(f"    {row.get('source_id', '?'):16} {','.join(d.get('countries', [])) or '-':10} "
              f"{'URGENT ' if d.get('urgent') else '       '}{d.get('title', '')[:110]}")

dropped = [items[i] for i, d in decisions.items() if not d.get("conflict") and i in items]
section(f"judged not about conflict: {len(dropped)}")
for row in sorted(dropped, key=lambda r: r["source_id"]):
    print(f"    {row['source_id']:16} {row['title'][:120]}")
undecided = [r for i, r in items.items() if i not in decisions]
section(f"no AI decision (older than the window, or unanswered): {len(undecided)}")

conflicts = (load(root / "data" / "conflicts.json") or {}).get("conflicts", [])
section("conflict list")
for c in conflicts:
    print(f"{c['id']:22} {c.get('status', ''):10} stories={c.get('story_count', 0):3} reports={c.get('report_count', 0):3} "
          f"outlets={c.get('outlet_count', '-')!s:3} {c.get('names', {}).get('en', '')} / {c.get('names', {}).get('ko', '')}")
    if c.get("status") == "auto":
        for row in c.get("timeline", []):
            print(f"        {row['title'][:110]}")

alerts = (load(root / "data" / "alerts.json") or {}).get("alerts", [])
section(f"alerts: {len(alerts)}")
for a in alerts:
    print(f"    {a['credibility']:3} {a['time']} {a['title'][:110]}")

translated = [s for s in stories if s.get("titles")]
section(f"headlines in the other languages: {len(translated)} of {len(stories)} stories")
for s in translated[:40]:
    print(f"    [{s['priority']:6}] {s['title'][:110]}")
    for code in ("ko", "ja", "de", "ar"):
        print(f"        {code}: {s['titles'].get(code, '-')[:110]}")
for s in [s for s in stories if not s.get("titles")][:10]:
    print(f"    waiting: {s['title'][:100]}")

planes = load(root / "data" / "aircraft.json") or {}
craft = planes.get("aircraft", [])
section(f"aircraft: {len(craft)} generated_at {planes.get('generated_at')}")
for field in ("callsign", "type", "category", "description", "operator", "registration", "speed_kt", "heading", "position_time"):
    print(f"    with {field:14} {sum(1 for p in craft if p.get(field) not in (None, ''))}")
lengths = sorted(len(p.get("track", [])) for p in craft)
if lengths:
    print(f"    trail points per aircraft: min {lengths[0]}, median {lengths[len(lengths) // 2]}, max {lengths[-1]}")
print("    categories:", sorted({p.get("category", "") for p in craft}))
print("    types:", sorted({p.get("type", "") for p in craft})[:60])
for p in craft[:5]:
    print("   ", json.dumps(p, ensure_ascii=False))

brief = load(root / "data" / "briefing.json") or {}
section(f"briefing: ai_generated={brief.get('ai_generated')} id={brief.get('id')}")
for code, doc in brief.get("texts", {}).items():
    print(f"--- [{code}] {doc.get('headline', '')}")
    for part in doc.get("sections", []):
        print(f"  # {part.get('title', '')}  ({len(part.get('story_ids', []))} stories)")
        print(f"    {part.get('text', '')}")

first = (load(root / "stories.first.json") or {}).get("stories")
if first is not None:
    before = {s["id"]: s for s in first}
    after = {s["id"]: s for s in stories}
    section(f"change since the first pass: {len(before)} -> {len(after)} stories")
    print("    gone:", [before[i]["title"][:60] for i in before if i not in after])
    print("    new:", [after[i]["title"][:60] for i in after if i not in before])
    for i in after:
        if i in before and (before[i]["title"] != after[i]["title"] or before[i].get("report_count") != after[i].get("report_count")):
            print(f"    changed [{i}] reports {before[i].get('report_count')} -> {after[i].get('report_count')}: "
                  f"{before[i]['title'][:50]!r} -> {after[i]['title'][:50]!r}")


# ---- Bluesky accounts: what they added, what is shown as unverified, and whether they are faster
from datetime import datetime  # noqa: E402

social = [s for s in stories if any(src.get("social") for src in s["sources"])]
section(f"Bluesky: {len(social)} of {len(stories)} stories name an account")
unverified = [s for s in stories if s.get("unverified")]
print(f"    unverified (observers only): {len(unverified)}")
for s in unverified:
    print(f"      score {s['credibility']['score']} {s['priority']:6} {[src['name'] for src in s['sources']]} | {s['title'][:200]}")
held = ((load(root / "state" / "last_report.news.json") or {}).get("report", {}).get("social", {}) or {}).get("held", [])
print(f"    held back for lack of support: {len(held)}")
for title in held:
    print(f"      {title}")
only = [s for s in social if all(src.get("social") for src in s["sources"]) and not s.get("unverified")]
print(f"    carried only by newsroom or official accounts (no feed has them): {len(only)}")
for s in only[:12]:
    print(f"      score {s['credibility']['score']} {s['priority']:6} {[src['name'] for src in s['sources']]} | {s['title'][:120]}")
counts: dict = {}
for s in social:
    for src in s["sources"]:
        if src.get("social"):
            counts[src["name"]] = counts.get(src["name"], 0) + 1
print("    stories per account:", sorted(counts.items(), key=lambda pair: -pair[1]))
leads = []
for s in social:
    by_kind: dict = {}
    for report in s.get("reports", []):
        kind = "post" if report["source"].endswith("(Bluesky)") else "feed"
        when = datetime.fromisoformat(report["published"])
        by_kind[kind] = min(by_kind.get(kind, when), when)
    if len(by_kind) == 2:
        leads.append(round((by_kind["feed"] - by_kind["post"]).total_seconds() / 60))
if leads:
    leads.sort()
    print(f"    stories with both a feed report and a post: {len(leads)}; the first post came before the first feed report in "
          f"{sum(1 for m in leads if m > 0)}, after it in {sum(1 for m in leads if m < 0)}; median lead of the post {leads[len(leads) // 2]} minutes "
          f"(all: {leads})")


# ---- Feeds whose headlines are not in English: which stories they joined, and how the headline reads in English
foreign_feeds = {"연합뉴스", "자유아시아방송 (RFA)"}
own = [s for s in stories if s.get("lang", "en") != "en"]
joined = [s for s in stories if s.get("lang", "en") == "en" and any(src["name"] in foreign_feeds for src in s["sources"])]
section(f"Not in English: {len(own)} stories keep a headline of their own language; {len(joined)} English-named stories also have such a report")
for s in own[:25]:
    print(f"    [{s.get('lang')}] {s['credibility']['score']:3} {s['priority']:6} {[src['name'] for src in s['sources']]} | {s['title'][:90]}")
    print(f"          en: {(s.get('titles') or {}).get('en', '- (not translated yet)')[:120]}")
for s in joined[:12]:
    print(f"    joined: {[src['name'] for src in s['sources']]} | {s['title'][:100]}")
