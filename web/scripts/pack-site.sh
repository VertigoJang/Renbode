#!/bin/bash
# SPDX-License-Identifier: AGPL-3.0-only
# Builds the web app and packs it for deploy/install.sh:  web/scripts/pack-site.sh <output.tar.gz>
# The sample data of the build is left out; a server serves its own data.
set -euo pipefail
out=$1
cd "$(dirname "$0")/.."
npm ci
npm run build
rm -rf dist/data
tar -C dist --sort=name --owner=0 --group=0 --numeric-owner --mtime="@$(git log -1 --format=%ct)" -czf "$out" .
sha256sum "$out"
