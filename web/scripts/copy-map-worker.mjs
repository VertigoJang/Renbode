// SPDX-License-Identifier: AGPL-3.0-only
// MapLibre runs part of its work in a separate worker file. Copy it next to the app so it is
// served from our own origin (no CDN) under a versioned path.
import { cpSync, mkdirSync, readFileSync, rmSync } from "node:fs";

const pkg = JSON.parse(readFileSync("node_modules/maplibre-gl/package.json", "utf8"));
const target = `public/vendor/maplibre/${pkg.version}`;
rmSync("public/vendor/maplibre", { recursive: true, force: true });
mkdirSync(target, { recursive: true });
for (const file of ["maplibre-gl-worker.mjs", "maplibre-gl-shared.mjs"]) {
  cpSync(`node_modules/maplibre-gl/dist/${file}`, `${target}/${file}`);
}
cpSync("node_modules/maplibre-gl/LICENSE.txt", `${target}/LICENSE.txt`);
console.log(`map worker copied to ${target}`);
