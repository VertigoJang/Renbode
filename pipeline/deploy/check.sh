#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
#
# Shows whether an installed Renbode is healthy. Changes nothing. Run as root to see everything:
#
#   sudo pipeline/deploy/check.sh
#
# Exit code 0 = every check passed, 1 = at least one failed.
set -uo pipefail

PORT=8787
bad=0
ok()   { printf '  ok    %s\n' "$*"; }
no()   { printf '  FAIL  %s\n' "$*"; bad=1; }
note() { printf '  note  %s\n' "$*"; }

echo "== units"
for unit in renbode-web.service renbode-news.timer renbode-aircraft.timer renbode-briefing.timer renbode-advisories.timer renbode-markets.timer renbode-briefing.path renbode-speech.path; do
  if systemctl is-active --quiet "$unit"; then ok "$unit active"; else no "$unit is $(systemctl is-active "$unit" 2>/dev/null)"; fi
done
now=$(date +%s)
age() { echo $(( now - $(stat -c %Y "$1") )); }
# A stage is healthy when it is not in the failed state and its last report is recent enough.
stage_ok() {  # stage, limit in seconds
  local file=/var/lib/renbode/state/last_report.$1.json
  if systemctl is-failed --quiet "renbode@$1.service"; then no "renbode@$1 failed (journalctl -u renbode@$1.service -n 30)"; return; fi
  if [ ! -f "$file" ]; then note "renbode@$1 has not finished a run yet"; return; fi
  local seconds; seconds=$(age "$file")
  if [ "$seconds" -le "$2" ]; then ok "renbode@$1 finished a run ${seconds}s ago"; else no "renbode@$1 last finished ${seconds}s ago (limit ${2}s)"; fi
}
stage_ok news 600
stage_ok aircraft 300
stage_ok briefing 14400
stage_ok advisories 5400
stage_ok markets 7800

echo "== files"
check_age() {  # file, limit in seconds
  if [ ! -f "$1" ]; then no "$1 is missing"; return; fi
  local seconds; seconds=$(age "$1")
  if [ "$seconds" -le "$2" ]; then ok "$1 is ${seconds}s old"; else no "$1 is ${seconds}s old (limit ${2}s)"; fi
}
check_age /var/lib/renbode/data/stories.json 600
# A network or source outage is recorded in the stage's report. Old aircraft data is then expected.
if grep -q '"outage"' /var/lib/renbode/state/last_report.aircraft.json 2>/dev/null; then
  note "aircraft source not reachable: $(grep -o '"outage": *"[^"]*"' /var/lib/renbode/state/last_report.aircraft.json | head -c 160) (the app shows the signal as lost; nothing to fix here)"
else
  check_age /var/lib/renbode/data/aircraft.json 300
fi
if grep -q '"outage": *true' /var/lib/renbode/state/last_report.news.json 2>/dev/null; then
  note "no news source answered in the last run: the app keeps showing the remembered reports"
fi
if [ -f /var/lib/renbode/data/briefing.json ]; then check_age /var/lib/renbode/data/briefing.json 14400; else note "no briefing yet (the first one comes at the next 3-hour mark or on breaking news)"; fi
mode=$(stat -c '%a %U:%G' /etc/renbode/env 2>/dev/null)
if [ "$mode" = "600 root:root" ]; then ok "/etc/renbode/env is $mode"; else no "/etc/renbode/env is '$mode' (expected 600 root:root)"; fi
if [ -r /etc/renbode/env ]; then
  if grep -qE '^RENBODE_LLM_API_KEY=.+' /etc/renbode/env; then ok "AI key is set"; else note "AI key is empty: running without AI"; fi
fi

echo "== listening"
lines=$(ss -ltnH "sport = :$PORT" 2>/dev/null)
if [ -z "$lines" ]; then no "nothing listens on port $PORT"
elif echo "$lines" | awk '{print $4}' | grep -qvE '^(127\.0\.0\.1|\[::1\]):'; then no "port $PORT listens beyond this machine: $(echo "$lines" | awk '{print $4}' | tr '\n' ' ')"
else ok "port $PORT listens on 127.0.0.1 only"; fi

echo "== web"
get() { curl -sS -m 10 -o /dev/null -w '%{http_code}' "$@" 2>/dev/null; }
[ "$(get "http://127.0.0.1:$PORT/")" = 200 ] && ok "app page answers 200" || no "app page: $(get "http://127.0.0.1:$PORT/")"
[ "$(get "http://127.0.0.1:$PORT/data/stories.json")" = 200 ] && ok "data answers 200" || no "data: $(get "http://127.0.0.1:$PORT/data/stories.json")"
headers=$(curl -sS -m 10 -D - -o /dev/null "http://127.0.0.1:$PORT/data/stories.json" 2>/dev/null)
echo "$headers" | grep -qi '^content-security-policy:' && ok "security header present" || no "Content-Security-Policy header missing"
etag=$(echo "$headers" | tr -d '\r' | awk 'tolower($1)=="etag:" {print $2}')
if [ -n "$etag" ] && [ "$(get -H "If-None-Match: $etag" "http://127.0.0.1:$PORT/data/stories.json")" = 304 ]; then ok "unchanged data answers 304 (no download)"; else no "conditional request did not answer 304"; fi
[ "$(get "http://127.0.0.1:$PORT/data/../state/feeds.json")" != 200 ] && [ "$(get "http://127.0.0.1:$PORT/state/feeds.json")" != 200 ] && ok "working files are not served" || no "working files are reachable over the web"

echo "== last reports"
for stage in news aircraft briefing advisories markets; do
  file=/var/lib/renbode/state/last_report.$stage.json
  [ -r "$file" ] && printf '  %s: %s\n' "$stage" "$(head -c 700 "$file" | tr -d '\n' | tr -s ' ')"
done
echo "== spoken alerts"
if [ -r /etc/renbode/tts.json ]; then
  if systemctl is-failed --quiet "renbode@speech.service"; then no "renbode@speech failed (journalctl -u renbode@speech.service -n 30)"; else ok "renbode@speech is not in the failed state"; fi
  voices=$(python3 -c 'import json,sys; d=json.load(open("/var/lib/renbode/data/alerts.json")); print(" ".join(v["id"]+"("+",".join(v["languages"])+")" for v in d.get("voices",[])) or "none")' 2>/dev/null || echo "?")
  echo "  voices offered: $voices"
  spoken=$(python3 -c 'import json; d=json.load(open("/var/lib/renbode/data/alerts.json")); a=d.get("alerts",[]); print(sum(1 for x in a if x.get("audio")), "of", len(a))' 2>/dev/null || echo "?")
  echo "  alerts with sound files: $spoken"
  tests=$(python3 -c 'import json; d=json.load(open("/var/lib/renbode/data/alerts.json")); print(" ".join(v["id"]+"("+",".join(sorted(v.get("test",{})))+")" for v in d.get("voices",[])) or "none")' 2>/dev/null || echo "?")
  echo "  sentences for trying a voice: $tests"
  heard=$(python3 -c 'import json; d=json.load(open("/var/lib/renbode/data/listen.json")); b=(d.get("briefing") or {}).get("audio") or {}; s=d.get("stories") or {}; print("briefing", " ".join(v+"("+",".join(sorted(b[v]))+")" for v in b) or "not yet", "| reports", len(s))' 2>/dev/null || echo "?")
  echo "  can be listened to: $heard"
  if [ -d /var/lib/renbode/data/audio/read ]; then echo "  readings: $(find /var/lib/renbode/data/audio/read -type f | wc -l) files, $(du -sh /var/lib/renbode/data/audio/read | cut -f1)"; fi
  if [ -d /var/lib/renbode/data/audio/alerts ]; then echo "  files: $(find /var/lib/renbode/data/audio/alerts -type f | wc -l), $(du -sh /var/lib/renbode/data/audio/alerts | cut -f1)"; fi
  file=/var/lib/renbode/state/last_report.speech.json
  [ -r "$file" ] && printf '  speech: %s\n' "$(head -c 700 "$file" | tr -d '\n' | tr -s ' ')"
else
  echo "  no speech engine on this machine (optional: deploy/install-voice.sh)"
fi
echo "== size"
du -sh /var/lib/renbode/data /var/lib/renbode/state /var/lib/renbode/site 2>/dev/null | sed 's/^/  /'

[ "$bad" -eq 0 ] && echo "RESULT: all checks passed" || echo "RESULT: at least one check FAILED"
exit "$bad"
