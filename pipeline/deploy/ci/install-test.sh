#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Runs the real install on a throwaway Debian 13 machine (a container with systemd) and checks it.
# usage: install-test.sh <repo dir> <site.tar.gz>
# AI settings are taken from the environment (RENBODE_LLM_*); without them the run has no AI.
#
# With BLOCK_COMMIT, BLOCK_SITE_URL and BLOCK_SHA set, the machine fetches everything itself the
# way a real server does: git clone at that commit, and the published web app from that address.
set -euo pipefail
repo=$1
site=$2
box=renbode-debian13
in_box() { docker exec "$box" bash -euo pipefail -c "$1"; }
step() { printf '\n######## %s\n' "$*"; }
expect() { if eval "$2"; then echo "  ok    $1"; else echo "  FAIL  $1"; failed=1; fi; }
failed=0

step "start a Debian 13 machine"
docker build -q -t renbode-deb13 -f "$repo/pipeline/deploy/ci/Dockerfile.debian13" "$repo/pipeline/deploy/ci" >/dev/null
docker run -d --name "$box" --privileged --cgroupns=host --tmpfs /run --tmpfs /run/lock --tmpfs /tmp \
  -v /sys/fs/cgroup:/sys/fs/cgroup:rw renbode-deb13 >/dev/null
for _ in $(seq 1 30); do
  state=$(docker exec "$box" systemctl is-system-running 2>/dev/null || true)
  case "$state" in running|degraded) break ;; esac
  sleep 2
done
in_box 'echo "system: $(systemctl is-system-running || true)"; . /etc/os-release; echo "$PRETTY_NAME"; systemctl --version | head -1; python3 -V'

step "prerequisite: caddy program without its own service"
in_box 'systemctl mask caddy.service && apt-get update -qq && DEBIAN_FRONTEND=noninteractive apt-get install -y -qq caddy git curl ca-certificates >/dev/null && caddy version'
expect "caddy.service did not start" '[ "$(docker exec "$box" systemctl is-active caddy.service || true)" != active ]'
expect "nothing listens on port 80" '[ -z "$(docker exec "$box" ss -ltnH "sport = :80")" ]'

step "put the repository at /opt/renbode"
if [ -n "${BLOCK_COMMIT:-}" ]; then
  echo "block mode: clone at $BLOCK_COMMIT, web app from $BLOCK_SITE_URL"
  in_box "git clone -q https://github.com/VertigoJang/Renbode.git /opt/renbode && git -C /opt/renbode checkout -q --detach $BLOCK_COMMIT && git -C /opt/renbode rev-parse HEAD"
  expect "the checkout is the pinned commit" '[ "$(docker exec "$box" git -C /opt/renbode rev-parse HEAD)" = "$BLOCK_COMMIT" ]'
  in_box "curl -fsSL -o /root/site.tar.gz '$BLOCK_SITE_URL' && ls -l /root/site.tar.gz && sha256sum /root/site.tar.gz"
  sum=$BLOCK_SHA
else
  docker exec "$box" mkdir -p /opt/renbode
  git -C "$repo" archive HEAD | docker exec -i "$box" tar -x -C /opt/renbode   # exactly what a clone holds
  docker cp "$site" "$box:/root/site.tar.gz"
  in_box 'chown -R root:root /opt/renbode && ls /opt/renbode'
  sum=$(sha256sum "$site" | cut -d" " -f1)
fi

step "install.sh --no-start"
in_box "/opt/renbode/pipeline/deploy/install.sh --site /root/site.tar.gz --sha256 $sum --no-start"
expect "a wrong checksum is refused" '! docker exec "$box" /opt/renbode/pipeline/deploy/install.sh --site /root/site.tar.gz --sha256 0000 --no-start >/dev/null 2>&1'

step "settings (the key goes into /etc/renbode/env on the machine)"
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
expect "settings file is root only" '[ "$(docker exec "$box" stat -c "%a %U:%G" /etc/renbode/env)" = "600 root:root" ]'
expect "the job user cannot read the key file" '! docker exec "$box" runuser -u renbode -- cat /etc/renbode/env >/dev/null 2>&1'

step "first run and start"
in_box 'time systemctl start renbode@aircraft.service; time systemctl start renbode@news.service
systemctl enable --now renbode-web.service renbode-news.timer renbode-aircraft.timer renbode-briefing.timer renbode-advisories.timer renbode-markets.timer renbode-briefing.path renbode-speech.path 2>&1 | tail -2'
sleep 3
in_box '/opt/renbode/pipeline/deploy/check.sh' || failed=1

step "one briefing by hand"
in_box 'time systemctl start renbode@briefing.service; ls -l /var/lib/renbode/data/'
expect "briefing file written" 'docker exec "$box" test -s /var/lib/renbode/data/briefing.json'

step "let the timers work for a while"
sleep 250
in_box 'systemctl list-timers "renbode*" --no-pager; echo; journalctl -q --no-pager -u "renbode@*" | grep -cE "Finished|Deactivated successfully" | sed "s/^/finished runs in journal: /"'
news_runs=$(in_box 'journalctl -q --no-pager -u renbode@news.service | grep -c "Finished" || true')
plane_runs=$(in_box 'journalctl -q --no-pager -u renbode@aircraft.service | grep -c "Finished" || true')
echo "news runs: $news_runs, aircraft runs: $plane_runs"
expect "news ran again on its timer" '[ "$news_runs" -ge 2 ]'
expect "aircraft ran every two minutes" '[ "$plane_runs" -ge 2 ]'

step "extra briefing on a request file"
in_box 'runuser -u renbode -- sh -c "date -u +%FT%TZ > /var/lib/renbode/state/briefing.request"'
sleep 20
expect "request file was taken" '! docker exec "$box" test -e /var/lib/renbode/state/briefing.request'
in_box 'journalctl -q --no-pager -u renbode@briefing.service | tail -4'

step "reachability"
ip=$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}' "$box")
expect "the app is NOT reachable from outside the machine ($ip:8787)" '! curl -s -m 5 -o /dev/null "http://$ip:8787/"'
in_box 'ss -ltnp | sed -n 1,12p'

step "install.sh a second time (must keep settings and data)"
in_box "/opt/renbode/pipeline/deploy/install.sh --site /root/site.tar.gz --sha256 $sum" | tail -6
expect "settings untouched by the second install" '[ "$(docker exec "$box" sh -c "sha256sum /etc/renbode/env | cut -d\" \" -f1")" = "$env_before" ]'
in_box '/opt/renbode/pipeline/deploy/check.sh' || failed=1

step "restart the machine: everything must come back by itself"
docker restart "$box" >/dev/null
for _ in $(seq 1 30); do
  state=$(docker exec "$box" systemctl is-system-running 2>/dev/null || true)
  case "$state" in running|degraded) break ;; esac
  sleep 2
done
sleep 75
in_box '/opt/renbode/pipeline/deploy/check.sh' || failed=1

step "load of one run (measured by running the same command by hand as the job user)"
in_box 'cd /opt/renbode/pipeline
set -a; . /etc/renbode/env; set +a
for stage in aircraft news; do
  echo "--- $stage"
  runuser -u renbode --preserve-environment -- /usr/bin/time -f "cpu user %U s, cpu system %S s, wall %e s, peak memory %M KB" \
    python3 -m renbode_pipeline.run $stage --out /var/lib/renbode/data --state /var/lib/renbode/state >/dev/null
done'

step "load and logs"
in_box 'systemctl show renbode-web.service -p MemoryCurrent -p CPUUsageNSec -p TasksCurrent
echo; du -sh /var/lib/renbode/data /var/lib/renbode/state /var/lib/renbode/site; journalctl --disk-usage
echo; for u in renbode@news.service renbode-web.service; do systemd-analyze security "$u" --no-pager 2>/dev/null | tail -1; done
echo; echo "--- journal, warnings and errors of renbode units"; journalctl -q --no-pager -p warning -u "renbode*" | tail -30
echo; echo "--- journal, last lines of each stage"
for s in news aircraft briefing; do journalctl -q --no-pager -u "renbode@$s.service" -o cat | grep "^{" | tail -2 | cut -c1-900; done
journalctl -q --no-pager -u renbode-web.service -o cat | tail -5 | cut -c1-300'

step "uninstall.sh"
in_box '/opt/renbode/pipeline/deploy/uninstall.sh'
expect "no renbode unit files left" '[ -z "$(docker exec "$box" sh -c "ls /etc/systemd/system | grep -i renbode || true")" ]'
expect "port 8787 closed" '[ -z "$(docker exec "$box" ss -ltnH "sport = :8787")" ]'
expect "no renbode timer left" '[ -z "$(docker exec "$box" sh -c "systemctl list-timers --all --no-pager | grep renbode || true")" ]'
expect "data kept without --purge" 'docker exec "$box" test -s /var/lib/renbode/data/stories.json'
in_box '/opt/renbode/pipeline/deploy/uninstall.sh --purge'
expect "purge removed data, settings and user" '! docker exec "$box" sh -c "test -e /var/lib/renbode || test -e /etc/renbode || id renbode" >/dev/null 2>&1'
expect "the repository is untouched" 'docker exec "$box" test -x /opt/renbode/pipeline/deploy/install.sh'

step "result"
if [ "$failed" -eq 0 ]; then echo "INSTALL TEST PASSED"; else echo "INSTALL TEST FAILED"; fi
exit "$failed"
