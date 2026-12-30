#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Tests an update the way a real server gets one: a Debian 13 machine runs an earlier version,
# then fetches a newer commit and its published web app and runs install.sh again. After that it
# checks an outage of the aircraft source and a way back to the earlier version.
#
# usage: update-test.sh <repo dir>
# needs: FROM_COMMIT FROM_SITE_URL FROM_SHA  TO_COMMIT TO_SITE_URL TO_SHA
# AI settings are taken from the environment (RENBODE_LLM_*); without them the run has no AI.
set -euo pipefail
repo=$1
box=renbode-debian13-update
in_box() { docker exec "$box" bash -euo pipefail -c "$1"; }
step() { printf '\n######## %s\n' "$*"; }
expect() { if eval "$2"; then echo "  ok    $1"; else echo "  FAIL  $1"; failed=1; fi; }
failed=0
for name in FROM_COMMIT FROM_SITE_URL FROM_SHA TO_COMMIT TO_SITE_URL TO_SHA; do
  [ -n "${!name:-}" ] || { echo "missing $name" >&2; exit 2; }
done

step "start a Debian 13 machine"
docker build -q -t renbode-deb13 -f "$repo/pipeline/deploy/ci/Dockerfile.debian13" "$repo/pipeline/deploy/ci" >/dev/null
docker run -d --name "$box" --privileged --cgroupns=host --tmpfs /run --tmpfs /run/lock --tmpfs /tmp \
  -v /sys/fs/cgroup:/sys/fs/cgroup:rw renbode-deb13 >/dev/null
for _ in $(seq 1 30); do
  state=$(docker exec "$box" systemctl is-system-running 2>/dev/null || true)
  case "$state" in running|degraded) break ;; esac
  sleep 2
done
in_box 'systemctl mask caddy.service && apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq caddy git curl ca-certificates >/dev/null && caddy version'

step "the earlier version: $FROM_COMMIT"
in_box "git clone -q https://github.com/VertigoJang/Renbode.git /opt/renbode && git -C /opt/renbode checkout -q --detach $FROM_COMMIT"
in_box "curl -fsSL -o /root/site-old.tar.gz '$FROM_SITE_URL' && /opt/renbode/pipeline/deploy/install.sh --site /root/site-old.tar.gz --sha256 $FROM_SHA --no-start" | tail -4
docker exec -e K="${RENBODE_LLM_API_KEY:-}" -e B="${RENBODE_LLM_BASE_URL:-}" -e C="${RENBODE_LLM_MODEL_CLASSIFY:-}" \
  -e W="${RENBODE_LLM_MODEL_BRIEFING:-}" -e T="${RENBODE_LLM_MODEL_TRANSLATE:-}" "$box" python3 -c '
import os, re
path = "/etc/renbode/env"
text = open(path, encoding="utf-8").read()
for name, key in (("RENBODE_LLM_API_KEY", "K"), ("RENBODE_LLM_BASE_URL", "B"), ("RENBODE_LLM_MODEL_CLASSIFY", "C"),
                  ("RENBODE_LLM_MODEL_BRIEFING", "W"), ("RENBODE_LLM_MODEL_TRANSLATE", "T")):
    value = os.environ.get(key, "")
    if value:
        text = re.sub(rf"(?m)^{name}=.*$", lambda _m: f"{name}={value}", text)
open(path, "w", encoding="utf-8").write(text)
print("AI key set:", bool(os.environ.get("K")))
'
env_before=$(in_box 'sha256sum /etc/renbode/env | cut -d" " -f1')
in_box 'systemctl start renbode@aircraft.service; systemctl start renbode@news.service
systemctl enable --now renbode-web.service renbode-news.timer renbode-aircraft.timer renbode-briefing.timer renbode-briefing.path 2>&1 | tail -1
# An earlier version that already has spoken alerts expects its own unit to be on.
if [ -e /etc/systemd/system/renbode-speech.path ]; then systemctl enable --now renbode-speech.path 2>&1 | tail -1; fi'
sleep 5
in_box '/opt/renbode/pipeline/deploy/check.sh | grep -E "FAIL|RESULT"' || failed=1
old_page=$(in_box 'curl -s http://127.0.0.1:8787/ | sha256sum | cut -d" " -f1')
decisions_before=$(in_box 'python3 -c "import json; print(len(json.load(open(\"/var/lib/renbode/state/ai_items.json\"))))" 2>/dev/null || echo 0')
echo "headlines already judged by the AI: $decisions_before"
sleep 70

step "archives that must be refused (long lists, the bad entry at the end)"
in_box "git -C /opt/renbode fetch -q origin && git -C /opt/renbode checkout -q --detach $TO_COMMIT"
docker exec "$box" python3 -c '
import io, tarfile
def build(path, last):
    with tarfile.open(path, "w:gz") as tar:
        def add(name, data=b"x", kind=tarfile.REGTYPE, link=""):
            info = tarfile.TarInfo(name); info.type = kind; info.linkname = link; info.size = len(data) if kind == tarfile.REGTYPE else 0
            tar.addfile(info, io.BytesIO(data) if kind == tarfile.REGTYPE else None)
        add("./index.html", b"<!doctype html>")
        for n in range(30000):
            add(f"./filler/{n}.txt")
        last(add)
build("/root/bad-link.tar.gz", lambda add: add("./zz-link", kind=tarfile.SYMTYPE, link="/etc/shadow"))
build("/root/bad-path.tar.gz", lambda add: add("../zz-outside"))
print("archives built")
'
page_before=$(in_box 'curl -s http://127.0.0.1:8787/ | sha256sum | cut -d" " -f1')
expect "an archive with a link is refused" '! docker exec "$box" /opt/renbode/pipeline/deploy/install.sh --site /root/bad-link.tar.gz --no-start >/dev/null 2>&1'
expect "an archive with a parent path is refused" '! docker exec "$box" /opt/renbode/pipeline/deploy/install.sh --site /root/bad-path.tar.gz --no-start >/dev/null 2>&1'
in_box '/opt/renbode/pipeline/deploy/install.sh --site /root/bad-link.tar.gz --no-start 2>&1 | tail -1 || true'
expect "the refused archives changed nothing on the page" '[ "$(docker exec "$box" sh -c "curl -s http://127.0.0.1:8787/ | sha256sum | cut -d\" \" -f1")" = "$page_before" ]'
expect "nothing was unpacked outside the site folder" '! docker exec "$box" test -e /var/lib/renbode/zz-outside'
in_box "git -C /opt/renbode checkout -q --detach $FROM_COMMIT"

step "the update, with the commands a server owner types: $TO_COMMIT"
in_box "curl -fL -sS -o /root/site-new.tar.gz '$TO_SITE_URL' && ls -l /root/site-new.tar.gz
git -C /opt/renbode fetch -q origin
git -C /opt/renbode checkout -q --detach $TO_COMMIT
time /opt/renbode/pipeline/deploy/install.sh --site /root/site-new.tar.gz --sha256 $TO_SHA" | tail -12
expect "the checkout is the new commit" '[ "$(docker exec "$box" git -C /opt/renbode rev-parse HEAD)" = "$TO_COMMIT" ]'
expect "settings untouched by the update" '[ "$(docker exec "$box" sh -c "sha256sum /etc/renbode/env | cut -d\" \" -f1")" = "$env_before" ]'
sleep 5
in_box '/opt/renbode/pipeline/deploy/check.sh' || failed=1
code() { docker exec "$box" curl -s -m 10 -o /dev/null -w '%{http_code}' "http://127.0.0.1:8787$1"; }
expect "the page changed" '[ "$(docker exec "$box" sh -c "curl -s http://127.0.0.1:8787/ | sha256sum | cut -d\" \" -f1")" != "$old_page" ]'
expect "satellite tile zoom 0 is served" '[ "$(code /tiles/earth/0/0/0.jpeg)" = 200 ]'
expect "satellite tile zoom 7 is served" '[ "$(code /tiles/earth/7/109/49.jpeg)" = 200 ]'
expect "night lights picture is served" '[ "$(code /earth/lights.webp)" = 200 ]'
expect "tiles carry a cache header (new web server config is loaded)" 'docker exec "$box" curl -s -m 10 -D - -o /dev/null http://127.0.0.1:8787/tiles/earth/0/0/0.jpeg | grep -qi "^cache-control: public, max-age=2592000"'
expect "a missing tile answers 404, not the app page" '[ "$(code /tiles/earth/9/0/0.jpeg)" = 404 ]'
in_box 'python3 - <<"PY"
import json
s = json.load(open("/var/lib/renbode/data/stories.json"))
a = json.load(open("/var/lib/renbode/data/aircraft.json"))
r = json.load(open("/var/lib/renbode/state/last_report.news.json"))["report"]
print("stories", len(s["stories"]), "sources reached", s.get("sources_reached"), "of", s.get("sources_total"))
print("stories with translated headlines", sum(1 for x in s["stories"] if x.get("titles")))
print("news report ai:", json.dumps(r.get("ai"))[:300])
print("news report titles:", json.dumps(r.get("titles"))[:300])
print("aircraft", len(a["aircraft"]), "with a trail field", sum(1 for p in a["aircraft"] if "track" in p))
PY'
expect "stories file says how many sources answered" 'docker exec "$box" grep -q "\"sources_reached\"" /var/lib/renbode/data/stories.json'
expect "aircraft carry their trail" 'docker exec "$box" grep -q "\"track\"" /var/lib/renbode/data/aircraft.json'
sent=$(in_box 'python3 -c "import json; r=json.load(open(\"/var/lib/renbode/state/last_report.news.json\"))[\"report\"]; print((r.get(\"ai\") or {}).get(\"sent\", 0))"')
# Posts of Bluesky accounts are new to a version that did not read them: they are sent for the first time, not again.
posts=$(in_box 'python3 -c "import json; r=json.load(open(\"/var/lib/renbode/state/last_report.news.json\"))[\"report\"]; print((r.get(\"social\") or {}).get(\"with_conflict_words\", 0))"')
echo "headlines sent to the AI by the first run after the update: $sent (judged before: $decisions_before; posts read for the first time: $posts)"
if [ "$decisions_before" -gt 50 ]; then
  expect "earlier AI decisions were kept (few headlines sent again)" '[ "$sent" -lt $((60 + posts)) ]'
fi
if [ -n "${RENBODE_LLM_API_KEY:-}" ]; then
  sleep 200   # one or two more news runs, so headline translation gets its turns
  in_box 'python3 -c "
import json
s = json.load(open(\"/var/lib/renbode/data/stories.json\"))[\"stories\"]
print(\"translated\", sum(1 for x in s if x.get(\"titles\")), \"of\", len(s))
for x in s[:3]: print(\"  \", x[\"title\"][:80], \"=>\", (x.get(\"titles\") or {}).get(\"ko\", \"-\")[:80])
"'
  expect "headlines were translated" 'docker exec "$box" grep -q "\"titles\":{\"ko\"" /var/lib/renbode/data/stories.json'
fi

step "the aircraft source goes away: recorded, not a failure"
in_box 'echo "127.0.0.1 api.adsb.lol" >> /etc/hosts; systemctl start renbode@aircraft.service; echo "exit of the start command: $?"'
in_box 'cat /var/lib/renbode/state/last_report.aircraft.json | head -c 400; echo'
expect "the report says outage" 'docker exec "$box" grep -q "\"outage\"" /var/lib/renbode/state/last_report.aircraft.json'
expect "the service is not in the failed state" '! docker exec "$box" systemctl is-failed --quiet renbode@aircraft.service'
expect "no unit of the machine is failed" '[ -z "$(docker exec "$box" systemctl list-units --failed --no-legend --no-pager | grep renbode || true)" ]'
sleep 130
in_box '/opt/renbode/pipeline/deploy/check.sh | sed -n "1,14p;\$p"' || failed=1
expect "the last snapshot is still there" 'docker exec "$box" test -s /var/lib/renbode/data/aircraft.json'
# /etc/hosts is a mounted file in a container: it can be rewritten but not replaced.
in_box 'grep -v "api.adsb.lol" /etc/hosts > /root/hosts.clean; cat /root/hosts.clean > /etc/hosts; systemctl start renbode@aircraft.service; head -c 200 /var/lib/renbode/state/last_report.aircraft.json; echo'
expect "after the source is back the report is normal again" '! docker exec "$box" grep -q "\"outage\"" /var/lib/renbode/state/last_report.aircraft.json'

step "the way back to the earlier version"
# Units the earlier version does not know are taken away first, as the instructions for going back say.
in_box "systemctl disable --now renbode-speech.path 2>/dev/null || true
rm -f /etc/systemd/system/renbode-speech.path /var/lib/renbode/state/speech.request
rm -rf /etc/systemd/system/renbode@speech.service.d
systemctl daemon-reload
git -C /opt/renbode checkout -q --detach $FROM_COMMIT
/opt/renbode/pipeline/deploy/install.sh --site /root/site-old.tar.gz --sha256 $FROM_SHA" | tail -4
sleep 5
in_box '/opt/renbode/pipeline/deploy/check.sh | tail -12' || failed=1
expect "the earlier page is back" '[ "$(docker exec "$box" sh -c "curl -s http://127.0.0.1:8787/ | sha256sum | cut -d\" \" -f1")" = "$old_page" ]'
expect "settings still untouched" '[ "$(docker exec "$box" sh -c "sha256sum /etc/renbode/env | cut -d\" \" -f1")" = "$env_before" ]'

step "journal, warnings and errors of renbode units"
in_box 'journalctl -q --no-pager -p warning -u "renbode*" | tail -20; du -sh /var/lib/renbode/site /var/lib/renbode/state'

step "result"
if [ "$failed" -eq 0 ]; then echo "UPDATE TEST PASSED"; else echo "UPDATE TEST FAILED"; fi
exit "$failed"
