#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Installs the speech engine on a throwaway Debian 13 machine (a container with systemd), lets the
# real service speak one alert in every voice and language, and removes it again.
# usage: voice-test.sh <repo dir> <folder for the sound files it copies out>
# With RENBODE_LLM_API_KEY and RENBODE_LLM_BASE_URL set, the Gemini voice is tried too (one request).
set -euo pipefail
repo=$1
samples=$2
box=renbode-voice
in_box() { docker exec "$box" bash -euo pipefail -c "$1"; }
step() { printf '\n######## %s\n' "$*"; }
expect() { if eval "$2"; then echo "  ok    $1"; else echo "  FAIL  $1"; failed=1; fi; }
failed=0
mkdir -p "$samples"

step "start a Debian 13 machine"
docker build -q -t renbode-deb13 -f "$repo/pipeline/deploy/ci/Dockerfile.debian13" "$repo/pipeline/deploy/ci" >/dev/null
docker run -d --name "$box" --privileged --cgroupns=host --tmpfs /run --tmpfs /run/lock --tmpfs /tmp \
  -v /sys/fs/cgroup:/sys/fs/cgroup:rw renbode-deb13 >/dev/null
for _ in $(seq 1 30); do
  state=$(docker exec "$box" systemctl is-system-running 2>/dev/null || true)
  case "$state" in running|degraded) break ;; esac
  sleep 2
done
in_box '. /etc/os-release; echo "$PRETTY_NAME"; python3 -V; nproc; grep -m1 "model name" /proc/cpuinfo; free -m | sed -n 2p'
in_box 'systemctl mask caddy.service >/dev/null 2>&1 && apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq caddy git curl ca-certificates >/dev/null && caddy version | head -1'

step "Renbode itself (a one-page stand-in for the web app)"
docker exec "$box" mkdir -p /opt/renbode
git -C "$repo" archive HEAD | docker exec -i "$box" tar -x -C /opt/renbode
in_box 'chown -R root:root /opt/renbode; mkdir /root/site && echo "<!doctype html><title>stand-in</title>" > /root/site/index.html && tar -czf /root/site.tar.gz -C /root/site .
/opt/renbode/pipeline/deploy/install.sh --site /root/site.tar.gz | tail -4'
if [ -n "${RENBODE_LLM_API_KEY:-}" ]; then
  docker exec -e K="$RENBODE_LLM_API_KEY" -e B="${RENBODE_LLM_BASE_URL:-}" "$box" python3 -c '
import os, re
path = "/etc/renbode/env"
text = open(path, encoding="utf-8").read()
for name, key in (("RENBODE_LLM_API_KEY", "K"), ("RENBODE_LLM_BASE_URL", "B")):
    text = re.sub(rf"(?m)^#?\s*{name}=.*$", lambda _m: f"{name}={os.environ[key]}", text)
open(path, "w", encoding="utf-8").write(text)
print("key set for the Gemini voice")'
fi

step "without Python's venv the installer stops and says what is missing"
expect "stops without python3-venv" '! docker exec "$box" /opt/renbode/pipeline/deploy/install-voice.sh >/tmp/novenv.log 2>&1'
tail -2 /tmp/novenv.log
in_box 'DEBIAN_FRONTEND=noninteractive apt-get install -y -qq python3-venv >/dev/null && echo "python3-venv installed"'

step "install-voice.sh"
in_box 'systemctl stop renbode-news.timer'   # the test writes its own alert below; the timer would replace it
in_box 'time /opt/renbode/pipeline/deploy/install-voice.sh'
expect "settings file written and marked" 'docker exec "$box" grep -q "install-voice.sh" /etc/renbode/tts.json'
expect "the job user cannot change the model" '! docker exec "$box" runuser -u renbode -- sh -c "touch /var/lib/renbode/tts/store/model/x" 2>/dev/null'
expect "the job user cannot change the engine" '! docker exec "$box" runuser -u renbode -- sh -c "touch /var/lib/renbode/tts/venv/x" 2>/dev/null'
in_box 'echo "--- model files"; cat /var/lib/renbode/tts/model.sha256; du -sh /var/lib/renbode/tts/*'

step "one alert, spoken by the service itself"
# The installer left the server reading the briefing and every report of the real news. For a test
# that ends in minutes: stop that, and give the server two reports and a briefing of its own.
in_box 'systemctl stop renbode-speech.path; systemctl stop renbode@speech.service 2>/dev/null || true
grep -q "\"listen\": {\"briefing\": true, \"stories\": true, \"max_stories\": 60}" /etc/renbode/tts.json
python3 - <<PY
import json
path = "/etc/renbode/tts.json"
doc = json.load(open(path))
doc["listen"] = {"briefing": True, "stories": True, "max_stories": 2, "languages": ["ko", "en"]}
json.dump(doc, open(path, "w"), ensure_ascii=False, indent=1)
now = "'"$(date -u +%FT%TZ)"'"
stories = [
 {"id": "t1", "title": "Ceasefire talks resume in Geneva", "titles": {"ko": "제네바에서 휴전 회담 재개"}, "updated": now, "published": now, "priority": "high",
  "report_count": 3, "countries": ["CH"], "sources": [{"id": "a", "name": "A", "type": "wire", "url": "https://example.org/1"}, {"id": "b", "name": "B", "type": "wire", "url": "https://example.org/2"}],
  "reports": [], "credibility": {"score": 70, "level": "medium", "factors": {}}},
 {"id": "t2", "title": "Aid convoy reaches the northern city", "titles": {"ko": "구호 차량 행렬, 북부 도시에 도착"}, "updated": now, "published": now, "priority": "medium",
  "report_count": 1, "countries": ["SD"], "sources": [{"id": "a", "name": "A", "type": "wire", "url": "https://example.org/3"}],
  "reports": [], "credibility": {"score": 50, "level": "low", "factors": {}}}]
json.dump({"generated_at": now, "sources_total": 2, "sources_reached": 2, "stories": stories, "countries": {}}, open("/tmp/stories.json", "w"), ensure_ascii=False)
ko = "러시아와 우크라이나는 새해 휴전을 앞두고 포로를 교환했다. 휴전이 임박했음에도 미사일과 무인기 공격이 이어져 여러 지역에서 정전이 발생했다. " * 4
en = "Russia and Ukraine exchanged prisoners ahead of the New Year truce. Despite the truce being close, missile and drone attacks went on and cut power in several regions. " * 4
texts = {"ko": {"headline": "세계 분쟁 브리핑", "sections": [{"title": "러시아와 우크라이나", "text": ko.strip(), "story_ids": []}]},
         "en": {"headline": "World conflict briefing", "sections": [{"title": "Russia and Ukraine", "text": en.strip(), "story_ids": []}]}}
json.dump({"id": "20261231T0000Z", "generated_at": now, "ai_generated": False, "model": None, "texts": texts, "audio": {}}, open("/tmp/briefing.json", "w"), ensure_ascii=False)
print("briefing length:", {k: len(v["sections"][0]["text"]) for k, v in texts.items()}, "characters")
PY
install -o renbode -g renbode -m 0644 /tmp/stories.json /var/lib/renbode/data/stories.json
install -o renbode -g renbode -m 0644 /tmp/briefing.json /var/lib/renbode/data/briefing.json
rm -rf /var/lib/renbode/data/audio/read /var/lib/renbode/state/speech.request; systemctl reset-failed renbode@speech.service 2>/dev/null || true
systemctl start renbode-speech.path'
in_box 'cat > /tmp/alerts.json <<JSON
{"generated_at": "'"$(date -u +%FT%TZ)"'", "alerts": [{"story_id": "test-1", "time": "'"$(date -u +%FT%TZ)"'", "credibility": 80, "countries": ["UA"], "outlets": 4,
 "title": "Russian missile attack pummels Ukraine hours before New Year ceasefire",
 "titles": {"ko": "러시아 미사일 공격, 새해 휴전 몇 시간 앞두고 우크라이나 강타", "ja": "ロシアのミサイル攻撃、新年の停戦を数時間後に控えたウクライナを直撃",
  "de": "Russischer Raketenangriff erschüttert die Ukraine Stunden vor der Neujahrs-Waffenruhe", "fr": "Une attaque de missiles russes frappe l Ukraine avant le cessez-le-feu du Nouvel An",
  "es": "Un ataque con misiles rusos golpea Ucrania horas antes del alto el fuego de Año Nuevo", "pt": "Ataque de mísseis russos atinge a Ucrânia horas antes do cessar-fogo de Ano Novo",
  "ru": "Российский ракетный удар обрушился на Украину за несколько часов до новогоднего перемирия", "ar": "هجوم صاروخي روسي يضرب أوكرانيا قبل ساعات من هدنة رأس السنة",
  "zh": "俄罗斯导弹袭击在新年停火前数小时重创乌克兰"}}]}
JSON
install -o renbode -g renbode -m 0644 /tmp/alerts.json /var/lib/renbode/data/alerts.json
rm -rf /var/lib/renbode/data/audio/alerts /var/lib/renbode/data/audio/test; rm -f /var/lib/renbode/state/speech.json
systemctl reset-failed renbode@speech.service 2>/dev/null || true
started=$(date +%s)
runuser -u renbode -- sh -c "date -u +%FT%TZ > /var/lib/renbode/state/speech.request"
for _ in $(seq 1 700); do
  sleep 2
  state=$(systemctl show -p ActiveState --value renbode@speech.service)
  if [ ! -e /var/lib/renbode/state/speech.request ] && [ "$state" != activating ] && [ "$state" != active ]; then break; fi
done
echo "all files after $(( $(date +%s) - started )) s (half a processor core, as on a real server)"
systemctl show renbode@speech.service -p Result -p MemoryPeak -p CPUUsageNSec -p ExecMainStatus
cat /var/lib/renbode/state/last_report.speech.json; echo
ls -l /var/lib/renbode/data/audio/alerts | sed -n 1,30p'
voices=2; [ -n "${RENBODE_LLM_API_KEY:-}" ] && voices=3
expect "the speech stage did not fail" '! docker exec "$box" systemctl is-failed --quiet renbode@speech.service'
expect "the request was taken" '! docker exec "$box" test -e /var/lib/renbode/state/speech.request'
count=$(in_box 'find /var/lib/renbode/data/audio/alerts -name "*.mp3" | wc -l')
expect "18 sound files from the local engine (2 voices x 9 languages), found $count" '[ "$count" -eq 18 ]'
expect "no Chinese file (the engine has no Chinese)" '[ -z "$(docker exec "$box" sh -c "ls /var/lib/renbode/data/audio/alerts | grep \"\\.zh\\.\" || true")" ]'
in_box 'python3 - <<PY
import json
doc = json.load(open("/var/lib/renbode/data/alerts.json"))
print("voices offered:", [(v["id"], len(v["languages"])) for v in doc["voices"]])
audio = doc["alerts"][0].get("audio", {})
print("alert has:", {voice: sorted(by) for voice, by in audio.items()})
assert sorted(audio.get("f1", {})) == sorted(["ko", "en", "ja", "de", "fr", "es", "pt", "ru", "ar"]), audio
assert sorted(audio.get("m1", {})) == sorted(audio["f1"])
print(audio["f1"]["ko"])
PY'
ko=$(in_box 'python3 -c "import json; print(json.load(open(\"/var/lib/renbode/data/alerts.json\"))[\"alerts\"][0][\"audio\"][\"f1\"][\"ko\"])"')
in_box "curl -s -D - -o /tmp/ko.mp3 http://127.0.0.1:8787/data/$ko | tr -d '\r' | grep -i -E '^HTTP|content-type|cache-control|content-length'; head -c 3 /tmp/ko.mp3 | od -An -tx1"
expect "the web server gives the file as MP3 sound" 'docker exec "$box" sh -c "curl -sI http://127.0.0.1:8787/data/$ko | tr -d \"\\r\" | grep -qi \"^content-type: audio/mpeg\""'
expect "sound files may be kept by the browser for a day" 'docker exec "$box" sh -c "curl -sI http://127.0.0.1:8787/data/$ko | tr -d \"\\r\" | grep -qi \"max-age=86400\""'
tests=$(in_box 'find /var/lib/renbode/data/audio/test -name "*.mp3" | wc -l')
expect "18 sentences for trying a voice (2 voices x 9 languages), found $tests" '[ "$tests" -eq 18 ]'
in_box 'python3 - <<PY
import json
doc = json.load(open("/var/lib/renbode/data/alerts.json"))
tests = {v["id"]: sorted(v.get("test", {})) for v in doc["voices"]}
print("can be tried:", tests)
assert tests["f1"] == sorted(["ko", "en", "ja", "de", "fr", "es", "pt", "ru", "ar"]), tests
assert tests["m1"] == tests["f1"], tests
PY'
try=$(in_box 'python3 -c "import json; print(json.load(open(\"/var/lib/renbode/data/alerts.json\"))[\"voices\"][0][\"test\"][\"ko\"])"')
expect "the sentence for trying a voice is served as MP3 sound and may be kept" 'docker exec "$box" sh -c "curl -sI http://127.0.0.1:8787/data/$try | tr -d \"\\r\" | grep -i -E \"^content-type: audio/mpeg|max-age=86400\" | wc -l | grep -qx 2"'
reads=$(in_box 'find /var/lib/renbode/data/audio/read -name "*.mp3" | wc -l')
expect "12 readings: the briefing (2 voices x ko, en) and two reports (2 x 2 x 2), found $reads" '[ "$reads" -eq 12 ]'
expect "no reading by the speech model (its allowance is for alerts)" '[ -z "$(docker exec "$box" sh -c "ls /var/lib/renbode/data/audio/read | grep gemini || true")" ]'
in_box 'python3 - <<PY
import json, subprocess
doc = json.load(open("/var/lib/renbode/data/listen.json"))
brief = doc["briefing"]
print("briefing:", brief["id"], {voice: sorted(by) for voice, by in brief["audio"].items()})
assert brief["id"] == "20261231T0000Z" and {voice: sorted(by) for voice, by in brief["audio"].items()} == {"f1": ["en", "ko"], "m1": ["en", "ko"]}, brief
assert {ident: {voice: sorted(by) for voice, by in found.items()} for ident, found in doc["stories"].items()} == {t: {"f1": ["en", "ko"], "m1": ["en", "ko"]} for t in ("t1", "t2")}, doc["stories"]
for name, path in (("briefing ko", brief["audio"]["f1"]["ko"]), ("briefing en", brief["audio"]["m1"]["en"]), ("report ko", doc["stories"]["t1"]["f1"]["ko"])):
    full = "/var/lib/renbode/data/" + path
    size = __import__("os").path.getsize(full)
    print(f"  {name}: {size} bytes")
    assert size > (60000 if name.startswith("briefing") else 8000), (name, size)   # a whole briefing is minutes of speech, not one sentence
print(brief["audio"]["f1"]["ko"])
PY'
read=$(in_box 'python3 -c "import json; print(json.load(open(\"/var/lib/renbode/data/listen.json\"))[\"briefing\"][\"audio\"][\"f1\"][\"ko\"])"')
expect "the reading of the briefing is served as MP3 sound and may be kept" 'docker exec "$box" sh -c "curl -sI http://127.0.0.1:8787/data/$read | tr -d \"\\r\" | grep -i -E \"^content-type: audio/mpeg|max-age=86400\" | wc -l | grep -qx 2"'
expect "the list of readings is served" 'docker exec "$box" sh -c "curl -s http://127.0.0.1:8787/data/listen.json | grep -q 20261231T0000Z"'
if [ "$voices" -eq 3 ]; then
  expect "the Gemini voice made its Korean file" '[ "$(docker exec "$box" sh -c "find /var/lib/renbode/data/audio/alerts -name \"*.gemini.ko.wav\" | wc -l")" -eq 1 ]'
fi
docker cp "$box:/var/lib/renbode/data/audio/alerts/." "$samples/" >/dev/null
docker cp "$box:/var/lib/renbode/data/audio/test/." "$samples/" >/dev/null
docker cp "$box:/var/lib/renbode/data/audio/read/." "$samples/" >/dev/null
ls "$samples" | head -30

step "asked again: nothing is made twice"
in_box 'before=$(journalctl -q --no-pager -u renbode@speech.service | grep -c "Finished" || true)
runuser -u renbode -- sh -c "date -u +%FT%TZ > /var/lib/renbode/state/speech.request"; sleep 12
after=$(journalctl -q --no-pager -u renbode@speech.service | grep -c "Finished" || true)
echo "speech runs: $before -> $after"; head -c 300 /var/lib/renbode/state/last_report.speech.json; echo'
expect "second run made nothing" 'docker exec "$box" grep -q "\"made\":0" /var/lib/renbode/state/last_report.speech.json'
in_box 'journalctl -q --no-pager -p warning -u "renbode@speech.service" | tail -8; echo "--- last engine lines"; journalctl -q --no-pager -u renbode@speech.service -o cat | tail -6 | cut -c1-400'

step "check.sh"
# The news schedule was stopped for the test's own alert: one real run now, so that the check
# does not depend on how fast this machine got here. A failed line is shown wherever it stands.
in_box 'systemctl start renbode-news.timer; systemctl start renbode@news.service || true; sleep 2; /opt/renbode/pipeline/deploy/check.sh | sed -n "/FAIL/p;/spoken alerts/,\$p"' || failed=1

step "restart the machine: the voices are still there"
docker restart "$box" >/dev/null
for _ in $(seq 1 30); do
  state=$(docker exec "$box" systemctl is-system-running 2>/dev/null || true)
  case "$state" in running|degraded) break ;; esac
  sleep 2
done
sleep 40
in_box '/opt/renbode/pipeline/deploy/check.sh | sed -n "/FAIL/p;/spoken alerts/,\$p"' || failed=1

step "install-voice.sh --remove"
in_box '/opt/renbode/pipeline/deploy/install-voice.sh --remove; sleep 3'
expect "engine, model and settings are gone" '! docker exec "$box" sh -c "test -e /var/lib/renbode/tts || test -e /etc/renbode/tts.json || test -e /var/lib/renbode/data/audio/alerts || test -e /var/lib/renbode/data/audio/test || test -e /var/lib/renbode/data/audio/read"'
expect "the alert list offers no voice any more" '[ "$(docker exec "$box" python3 -c "import json; print(len(json.load(open(\"/var/lib/renbode/data/alerts.json\")).get(\"voices\", [])))")" = 0 ]'
in_box '/opt/renbode/pipeline/deploy/check.sh | sed -n "/FAIL/p;/spoken alerts/,\$p"' || failed=1

step "result"
if [ "$failed" -eq 0 ]; then echo "VOICE TEST PASSED"; else echo "VOICE TEST FAILED"; fi
exit "$failed"
