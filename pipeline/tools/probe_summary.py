# SPDX-License-Identifier: AGPL-3.0-only
"""Print a short, readable summary of one pipeline run. Used by the probe workflow."""
import json
import sys
from pathlib import Path

root = Path(sys.argv[1])


def load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


for stage in ("news", "aircraft", "briefing"):
    print(f"== report: {stage}")
    print(json.dumps(load(root / "state" / f"last_report.{stage}.json"), ensure_ascii=False, indent=1))
stories = (load(root / "data" / "stories.json") or {}).get("stories", [])
print(f"== stories: {len(stories)}")
for s in stories[:60]:
    cred = s["credibility"]
    print(f"{s['priority']:6} {cred['score']:3} {cred['level']:6} src={len(s['sources'])} "
          f"{s['classified_by']:4} {','.join(s['countries']) or '-':12} | {s['title'][:100]}")
planes = load(root / "data" / "aircraft.json") or {}
print("== aircraft:", len(planes.get("aircraft", [])), "generated_at", planes.get("generated_at"))
brief = load(root / "data" / "briefing.json") or {}
print("== briefing: ai_generated", brief.get("ai_generated"), "model", brief.get("model"), "translate", brief.get("model_translate"))
print("   languages:", ",".join(sorted(brief.get("texts", {}))), "errors:", brief.get("errors"))
english = brief.get("texts", {}).get("en", {})
print("   headline:", str(english.get("headline", ""))[:160])
