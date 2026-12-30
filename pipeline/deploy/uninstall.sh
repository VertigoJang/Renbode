#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
#
# Undoes deploy/install.sh.
#
#   sudo pipeline/deploy/uninstall.sh            stop everything, remove the unit files
#   sudo pipeline/deploy/uninstall.sh --purge    also remove data, settings (with the AI key) and the user
#
# Never touched: the repository in /opt/renbode, the caddy package, firewall rules.
set -euo pipefail

purge=no
[ "${1:-}" = "--purge" ] && purge=yes
[ "$(id -u)" -eq 0 ] || { echo "STOP: run as root (sudo)" >&2; exit 1; }

ACTIVE=(renbode-news.timer renbode-aircraft.timer renbode-briefing.timer renbode-advisories.timer renbode-markets.timer renbode-briefing.path renbode-speech.path renbode-web.service)
FILES=(renbode@.service renbode-web.service renbode-news.timer renbode-aircraft.timer renbode-briefing.timer renbode-advisories.timer renbode-markets.timer renbode-briefing.path renbode-speech.path)

echo "== stopping"
systemctl disable --now "${ACTIVE[@]}" 2>/dev/null || true
systemctl stop 'renbode@*.service' 2>/dev/null || true
echo "== removing unit files"
for unit in "${FILES[@]}"; do rm -f "/etc/systemd/system/$unit"; done
rm -rf /etc/systemd/system/renbode@speech.service.d
systemctl daemon-reload
systemctl reset-failed 'renbode*' 2>/dev/null || true

if [ "$purge" = yes ]; then
  echo "== purge: data, settings, user"
  rm -rf /var/lib/renbode /var/lib/renbode-web /var/lib/private/renbode-web /etc/renbode
  if id renbode >/dev/null 2>&1; then userdel renbode; fi
else
  echo "kept: /var/lib/renbode (data, state, web app), /etc/renbode (settings), user renbode"
  echo "remove them too with: $0 --purge"
fi
echo "done"
