#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
#
# Installs Renbode on this machine: the pipeline (systemd timers) and a web server that
# listens on 127.0.0.1:8787 only. Nothing is opened to the network; a tunnel can be added later.
#
#   sudo pipeline/deploy/install.sh --site /path/to/site.tar.gz [--sha256 HEX] [--no-start]
#
# What it does, in order:
#   1. checks: root, systemd, python3 >= 3.10, caddy program, repo at /opt/renbode, port 8787 free
#   2. creates the system user "renbode" (no login, no home)
#   3. creates /var/lib/renbode/{data,state,site} and /etc/renbode
#   4. unpacks the built web app into /var/lib/renbode/site
#   5. copies env.example to /etc/renbode/env if there is none (an existing file is never touched)
#   6. installs the unit files into /etc/systemd/system
#   7. runs the aircraft and news stages once, then turns on the timers and the web server
#
# Spoken alerts made on this machine are a separate, optional step: deploy/install-voice.sh.
#
# It installs no packages, changes no firewall rule and does not touch caddy.service.
# Running it again is safe: it replaces its own files and keeps data, state and /etc/renbode/env.
# Undo with deploy/uninstall.sh.
set -euo pipefail

REPO=/opt/renbode
DEPLOY="$REPO/pipeline/deploy"
PORT=8787
UNITS=(renbode@.service renbode-web.service renbode-news.timer renbode-aircraft.timer renbode-briefing.timer renbode-advisories.timer renbode-markets.timer renbode-briefing.path renbode-speech.path)

site=""
sha=""
start=yes
while [ $# -gt 0 ]; do
  case "$1" in
    --site) site="${2:-}"; shift 2 ;;
    --sha256) sha="${2:-}"; shift 2 ;;
    --no-start) start=no; shift ;;
    -h|--help) sed -n '3,22p' "$0"; exit 0 ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
done

say() { printf '\n== %s\n' "$*"; }
fail() { echo "STOP: $*" >&2; exit 1; }

say "1/7 checks"
[ "$(id -u)" -eq 0 ] || fail "run as root (sudo)"
[ -d /run/systemd/system ] || fail "systemd is not running here"
[ "$(cd "$(dirname "$0")" && pwd)" = "$DEPLOY" ] || fail "the repository must be at $REPO (this script is at $(cd "$(dirname "$0")" && pwd))"
command -v python3 >/dev/null || fail "python3 is missing"
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || fail "python3 3.10 or newer is needed, found $(python3 -V 2>&1)"
[ -x /usr/bin/caddy ] || fail "/usr/bin/caddy is missing. Install it without starting its own service:
    systemctl mask caddy.service && apt-get install -y caddy"
[ -n "$site" ] || fail "--site /path/to/site.tar.gz is required (the built web app)"
[ -f "$site" ] || fail "no such file: $site"
if [ -n "$sha" ]; then
  echo "$sha  $site" | sha256sum -c - >/dev/null || fail "sha256 of $site does not match"
  echo "sha256 ok"
fi
# The archive must hold plain files below its top folder, with index.html there.
# The lists are read into variables first: with a pipe, grep stops at the first match, the
# sender is cut off, and under "pipefail" a match in a long list would count as no match.
listing=$(tar -tzf "$site")
details=$(tar -tvzf "$site")
if grep -qE '(^/|(^|/)\.\.(/|$))' <<<"$listing"; then fail "$site has absolute or parent paths"; fi
grep -qE '^(\./)?index\.html$' <<<"$listing" || fail "$site has no index.html at its top"
if grep -qE '^[lhbcps]' <<<"$details"; then fail "$site contains links or special files"; fi
if ! systemctl is-active --quiet renbode-web.service; then
  if ss -ltnH "sport = :$PORT" 2>/dev/null | grep -q .; then fail "port $PORT is already in use"; fi
fi
python3 -V; /usr/bin/caddy version | head -1

say "2/7 user"
if id renbode >/dev/null 2>&1; then
  echo "user renbode exists"
else
  useradd --system --no-create-home --home-dir /nonexistent --shell /usr/sbin/nologin --user-group renbode
  echo "user renbode created"
fi

say "3/7 folders"
install -d -m 0755 -o root -g root /var/lib/renbode /etc/renbode
install -d -m 0755 -o renbode -g renbode /var/lib/renbode/data
install -d -m 0750 -o renbode -g renbode /var/lib/renbode/state
ls -ld /var/lib/renbode /var/lib/renbode/data /var/lib/renbode/state /etc/renbode

say "4/7 web app"
rm -rf /var/lib/renbode/site.new
install -d -m 0755 -o root -g root /var/lib/renbode/site.new
tar -xzf "$site" -C /var/lib/renbode/site.new --no-same-owner --no-same-permissions
chown -R root:root /var/lib/renbode/site.new
chmod -R u=rwX,go=rX /var/lib/renbode/site.new
rm -rf /var/lib/renbode/site.old
[ -d /var/lib/renbode/site ] && mv /var/lib/renbode/site /var/lib/renbode/site.old
mv /var/lib/renbode/site.new /var/lib/renbode/site
rm -rf /var/lib/renbode/site.old
echo "$(find /var/lib/renbode/site -type f | wc -l) files in /var/lib/renbode/site"

say "5/7 settings"
if [ -e /etc/renbode/env ]; then
  echo "/etc/renbode/env exists: left as it is"
else
  install -m 0600 -o root -g root "$DEPLOY/env.example" /etc/renbode/env
  echo "/etc/renbode/env created without a key: the app runs without AI until you add one"
fi
install -m 0644 -o root -g root "$DEPLOY/Caddyfile" /etc/renbode/Caddyfile
/usr/bin/caddy validate --config /etc/renbode/Caddyfile --adapter caddyfile >/dev/null 2>&1 || fail "caddy rejects /etc/renbode/Caddyfile: run 'caddy validate --config /etc/renbode/Caddyfile --adapter caddyfile'"
echo "web server config ok"

say "6/7 units"
for unit in "${UNITS[@]}"; do
  install -m 0644 -o root -g root "$DEPLOY/$unit" "/etc/systemd/system/$unit"
done
install -d -m 0755 -o root -g root /etc/systemd/system/renbode@speech.service.d
install -m 0644 -o root -g root "$DEPLOY/renbode-speech-limits.conf" /etc/systemd/system/renbode@speech.service.d/limits.conf
systemctl daemon-reload
echo "installed: ${UNITS[*]}"
# On an update the web server is already running with the old configuration: load the new one.
systemctl try-restart renbode-web.service

say "7/7 first run"
if [ "$start" = no ]; then
  echo "--no-start: nothing started. Start later with:"
  echo "  systemctl start renbode@aircraft.service renbode@news.service renbode@advisories.service"
  echo "  systemctl enable --now renbode-web.service renbode-news.timer renbode-aircraft.timer renbode-briefing.timer renbode-advisories.timer renbode-markets.timer renbode-briefing.path renbode-speech.path"
  exit 0
fi
systemctl start renbode@aircraft.service || echo "aircraft stage failed (see: journalctl -u renbode@aircraft.service -n 30)"
systemctl start --no-block renbode@markets.service || true
systemctl start --no-block renbode@advisories.service || true   # asks four governments: it may take a minute, nothing waits for it
systemctl start renbode@news.service || fail "news stage failed (see: journalctl -u renbode@news.service -n 50)"
systemctl enable --now renbode-web.service renbode-news.timer renbode-aircraft.timer renbode-briefing.timer renbode-advisories.timer renbode-markets.timer renbode-briefing.path renbode-speech.path
sleep 2
systemctl is-active --quiet renbode-web.service || fail "web server did not start (see: journalctl -u renbode-web.service -n 30)"
echo
echo "Installed. Check with: $DEPLOY/check.sh"
echo "View from another computer:  ssh -L $PORT:127.0.0.1:$PORT <this machine>   then open http://localhost:$PORT"
