// SPDX-License-Identifier: AGPL-3.0-only
// The satellite picture of the globe: NASA Blue Marble (shaded relief and bathymetry) cut into
// map tiles, zoom 0 to 7, from the @freetiler/nasa-bluemarble package. They are copied next to
// the app so the globe is served from our own origin and no map server is contacted.
// Set RENBODE_TILE_MAXZOOM=5 for a small build (about 12 MB instead of about 120 MB).
import { cpSync, existsSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";

const source = "node_modules/@freetiler/nasa-bluemarble/tiles";
const target = "public/tiles/earth";
const maxZoom = Math.min(7, Number(process.env.RENBODE_TILE_MAXZOOM ?? 7));
const version = JSON.parse(readFileSync("node_modules/@freetiler/nasa-bluemarble/package.json", "utf8")).version;
const stamp = `${version} z0-${maxZoom}`;
if (existsSync(`${target}/.stamp`) && readFileSync(`${target}/.stamp`, "utf8") === stamp) {
  console.log(`earth tiles already in place (${stamp})`);
} else {
  rmSync(target, { recursive: true, force: true });
  mkdirSync(target, { recursive: true });
  for (let z = 0; z <= maxZoom; z += 1) cpSync(`${source}/${z}`, `${target}/${z}`, { recursive: true });
  writeFileSync(`${target}/.stamp`, stamp);
  console.log(`earth tiles copied to ${target} (${stamp})`);
}
writeFileSync("public/tiles/earth.json", JSON.stringify({ maxzoom: maxZoom, attribution: "NASA Earth Observatory" }));
