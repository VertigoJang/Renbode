#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
#
# Optional: lets this machine speak the alerts, so a listener's device needs no voice of its own.
#
#   sudo pipeline/deploy/install-voice.sh            install the speech engine and turn the voices on
#   sudo pipeline/deploy/install-voice.sh --remove   undo all of it
#
# Run deploy/install.sh first. What this does, in order:
#   1. checks: root, Renbode installed, Python 3.13 on x86_64 with venv, memory, free disk
#   2. puts the engine (Supertonic 3) into /var/lib/renbode/tts/venv, from voice-requirements.lock:
#      exact versions with the sha256 of every file, so a changed package is refused
#   3. fetches the model (about 400 MB, from huggingface.co) into /var/lib/renbode/tts/store as the
#      user renbode, compares it with voice-model.sha256, then makes it read-only
#   4. speaks one test sentence in each voice and reports time and memory
#   5. writes /etc/renbode/tts.json (voices f1, m1 and gemini) unless that file already exists
#   6. runs the news and speech stages once
#
# It installs no system package and changes no firewall rule. The running service never downloads
# anything for the engine and gives the engine no key.
#
# The model's weights are under the BigScience OpenRAIL-M licence (see DATA-ATTRIBUTION.md): among
# other things, the speech must be presented as machine-made. The app says so.
set -euo pipefail

REPO=/opt/renbode
DEPLOY="$REPO/pipeline/deploy"
BASE=/var/lib/renbode/tts
ENGINE="$REPO/pipeline/tools/tts_supertonic.py"
CONFIG=/etc/renbode/tts.json
MARK='"_made_by": "install-voice.sh"'

say() { printf '\n== %s\n' "$*"; }
fail() { echo "STOP: $*" >&2; exit 1; }
as_renbode() { runuser -u renbode -- env -i PATH=/usr/bin:/bin HOME="$BASE/home" "$@"; }

[ "$(id -u)" -eq 0 ] || fail "run as root (sudo)"

if [ "${1:-}" = "--remove" ]; then
  say "removing the speech engine"
  systemctl stop renbode@speech.service 2>/dev/null || true
  rm -f /var/lib/renbode/state/speech.request /var/lib/renbode/state/speech.json /var/lib/renbode/state/last_report.speech.json
  rm -rf "$BASE" /var/lib/renbode/data/audio/alerts /var/lib/renbode/data/audio/test /var/lib/renbode/data/audio/read
  if [ -f "$CONFIG" ] && grep -qF "$MARK" "$CONFIG"; then
    rm -f "$CONFIG"; echo "removed $CONFIG"
  elif [ -f "$CONFIG" ]; then
    echo "$CONFIG was not written by this script: left as it is"
  fi
  systemctl reset-failed renbode@speech.service 2>/dev/null || true
  systemctl start renbode@news.service 2>/dev/null || true   # writes the alert list again, without voices
  echo "done: alerts are read by the listener's own device again"
  exit 0
fi
[ $# -eq 0 ] || fail "unknown option: $1"

say "1/6 checks"
[ -d /run/systemd/system ] || fail "systemd is not running here"
[ "$(cd "$(dirname "$0")" && pwd)" = "$DEPLOY" ] || fail "the repository must be at $REPO"
id renbode >/dev/null 2>&1 && [ -d /var/lib/renbode/data ] || fail "Renbode is not installed here: run deploy/install.sh first"
[ -f /etc/systemd/system/renbode-speech.path ] || fail "this machine has an older Renbode: run deploy/install.sh of this version first"
[ "$(uname -m)" = x86_64 ] || fail "the package list is for x86_64, this machine is $(uname -m)"
python3 -c 'import sys; sys.exit(0 if sys.version_info[:2] == (3, 13) else 1)' || fail "the package list is for Python 3.13, found $(python3 -V 2>&1)"
python3 -c 'import venv, ensurepip' 2>/dev/null || fail "Python's venv is missing. On Debian:  apt-get install -y python3-venv"
total=$(awk '/^MemTotal:/ {print int($2/1024)}' /proc/meminfo)
free_now=$(awk '/^MemAvailable:/ {print int($2/1024)}' /proc/meminfo)
disk=$(df -Pm /var/lib/renbode | awk 'NR==2 {print $4}')
echo "memory: ${total} MB in all, ${free_now} MB available now; free disk: ${disk} MB"
[ "$free_now" -ge 1500 ] || fail "the engine needs about 700 MB while it speaks; only ${free_now} MB are available now"
[ "$disk" -ge 1500 ] || fail "about 700 MB of disk are needed; only ${disk} MB are free"
python3 -V

say "2/6 engine"
install -d -m 0755 -o root -g root "$BASE"
rm -rf "$BASE/venv"
python3 -m venv "$BASE/venv"
"$BASE/venv/bin/pip" install --quiet --disable-pip-version-check --no-cache-dir --only-binary :all: --require-hashes \
  -r "$DEPLOY/voice-requirements.lock" || { rm -rf "$BASE/venv"; fail "the packages could not be installed as listed"; }
"$BASE/venv/bin/python" -c 'import supertonic, onnxruntime, soundfile; print("engine", supertonic.__version__, "onnxruntime", onnxruntime.__version__)'
du -sh "$BASE/venv" | sed 's/^/  /'

say "3/6 model"
# The package fetches into a folder beside the model's, so the job user gets the folder above it
# for the time of the download.
install -d -m 0755 -o renbode -g renbode "$BASE/store" "$BASE/home" "$BASE/try"
chown -R renbode:renbode "$BASE/store"; chmod -R u+w "$BASE/store"
MODEL="$BASE/store/model"
ENV=(SUPERTONIC_CACHE_DIR="$MODEL" HF_HOME="$BASE/home/hf" OMP_NUM_THREADS=1 PYTHONDONTWRITEBYTECODE=1)
rm -f "$BASE/try/"*
printf '%s' '{"jobs": [{"lang": "en", "text": "This is a test.", "out": "'"$BASE"'/try/first.mp3", "voice": "F1"}]}' \
  | as_renbode "${ENV[@]}" RENBODE_TTS_DOWNLOAD=1 "$BASE/venv/bin/python" "$ENGINE" 2>&1 | tail -3 || true
[ -s "$BASE/try/first.mp3" ] || fail "the engine did not speak after fetching the model (is huggingface.co reachable?)"
[ -d "$MODEL" ] || fail "the model is not where it was expected ($MODEL)"
( cd "$MODEL" && find . -type f ! -path './.cache/*' ! -name '*.lock' -print0 | sort -z | xargs -0 sha256sum ) > "$BASE/model.sha256"
# The files that make up the model (networks, voices, settings) must be the ones this version was tested with.
if ( cd "$MODEL" && sha256sum --check --quiet --strict "$DEPLOY/voice-model.sha256" ); then
  echo "model files match voice-model.sha256 ($(wc -l < "$DEPLOY/voice-model.sha256") files)"
else
  echo "the model that was fetched is not the one this version was tested with" >&2
  rm -rf "$BASE/store"
  fail "model removed again; nothing was turned on"
fi
chown -R root:root "$BASE/store"; chmod -R a-w,a+rX "$BASE/store"; chmod u+w "$BASE/store"
du -sh "$MODEL" | sed 's/^/  /'

say "4/6 a test sentence in each voice (no downloads from here on)"
cat > "$BASE/try/jobs.json" <<EOF
{"jobs": [
 {"lang": "ko", "text": "속보. 시험 문장입니다. 2개 언론사 보도.", "out": "$BASE/try/f1.ko.mp3", "voice": "F1"},
 {"lang": "ko", "text": "속보. 시험 문장입니다. 2개 언론사 보도.", "out": "$BASE/try/m1.ko.mp3", "voice": "M1"},
 {"lang": "en", "text": "Breaking. This is a test sentence. Reported by 2 outlets.", "out": "$BASE/try/f1.en.mp3", "voice": "F1"}
]}
EOF
started=$(date +%s)
as_renbode "${ENV[@]}" HF_HUB_OFFLINE=1 "$BASE/venv/bin/python" -c '
import resource, runpy, sys
sys.argv = [sys.argv[1]]
try:
    runpy.run_path(sys.argv[0], run_name="__main__")
except SystemExit as stop:
    code = stop.code or 0
else:
    code = 0
print(f"memory at most: {resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024} MB", file=sys.stderr)
sys.exit(code)
' "$ENGINE" < "$BASE/try/jobs.json" 2>&1 | sed 's/^/  /' || true
echo "  three sentences took $(( $(date +%s) - started )) s on this machine"
for f in f1.ko m1.ko f1.en; do [ -s "$BASE/try/$f.mp3" ] || fail "no sound file for $f"; done
ls -l "$BASE/try" | sed 's/^/  /'

say "5/6 settings"
if [ -e "$CONFIG" ]; then
  echo "$CONFIG exists: left as it is"
else
  cat > "$CONFIG" <<EOF
{
  $MARK,
  "_note": "Voices for spoken alerts. f1 and m1 are made on this machine (Supertonic 3, no Chinese). gemini uses the key in /etc/renbode/env and Google's free daily allowance, so it speaks one language and stops for the day at max_per_day. Remove an entry to drop that voice; the order of the languages is the order the files are made in.",
  "voices": [
    {"id": "f1", "command": ["$BASE/venv/bin/python", "$ENGINE"], "style": "F1",
     "env": {"SUPERTONIC_CACHE_DIR": "$BASE/store/model", "HF_HOME": "$BASE/home/hf"},
     "languages": ["ko", "en", "ja", "de", "fr", "es", "pt", "ru", "ar"]},
    {"id": "m1", "command": ["$BASE/venv/bin/python", "$ENGINE"], "style": "M1",
     "env": {"SUPERTONIC_CACHE_DIR": "$BASE/store/model", "HF_HOME": "$BASE/home/hf"},
     "languages": ["ko", "en", "ja", "de", "fr", "es", "pt", "ru", "ar"]},
    {"id": "gemini", "api": "gemini", "model": "gemini-3.8-flash-tts", "speaker": "Kore", "languages": ["ko"], "max_per_day": 8}
  ],
  "_note_listen": "What f1 and m1 read when a listener presses listen: the whole briefing and the headline of each report. briefing and stories are each true (every language of the voice), false, or a list such as [\"ko\", \"en\"]; max_stories is how many reports (the weightiest first).",
  "listen": {"briefing": true, "stories": true, "max_stories": 60}
}
EOF
  chmod 0644 "$CONFIG"
  python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$CONFIG" || fail "$CONFIG is not valid"
  echo "$CONFIG written"
fi

say "6/6 first run"
systemctl start renbode@news.service || fail "news stage failed (see: journalctl -u renbode@news.service -n 50)"
# The news stage asks for speech when an alert has no sound file; wait a while for that run.
sleep 3
for _ in $(seq 1 120); do
  state=$(systemctl show -p ActiveState --value renbode@speech.service)
  if [ ! -e /var/lib/renbode/state/speech.request ] && [ "$state" != activating ] && [ "$state" != active ]; then break; fi
  sleep 2
done
if systemctl is-failed --quiet renbode@speech.service; then fail "speech stage failed (see: journalctl -u renbode@speech.service -n 50)"; fi
state=$(systemctl show -p ActiveState --value renbode@speech.service)
if [ -r /var/lib/renbode/state/last_report.speech.json ]; then
  echo "  $(head -c 600 /var/lib/renbode/state/last_report.speech.json)"
elif [ "$state" = activating ] || [ "$state" = active ] || [ -e /var/lib/renbode/state/speech.request ]; then
  echo "  the speech stage is still making sound files; it finishes by itself"
else
  echo "  no alert at the moment: the first sound files are made when the next alert arrives"
fi
echo "  sound files so far: $(find /var/lib/renbode/data/audio/alerts -type f 2>/dev/null | wc -l) for alerts, $(find /var/lib/renbode/data/audio/test -type f 2>/dev/null | wc -l) sentences for trying a voice, $(find /var/lib/renbode/data/audio/read -type f 2>/dev/null | wc -l) readings of the briefing and of reports (these follow over the next minutes)"
echo
echo "Voices are on. Check with: $DEPLOY/check.sh      Undo with: $0 --remove"
