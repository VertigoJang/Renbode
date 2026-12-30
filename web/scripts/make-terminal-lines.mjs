// SPDX-License-Identifier: AGPL-3.0-only
// Prints the coast and border lines that the terminal version draws its globe with, as the text
// block kept in terminal/renbode_tui.py (COAST). Source: Natural Earth 1:110m via world-atlas.
//   node scripts/make-terminal-lines.mjs > /tmp/coast.b85
// Format before packing: for each line a 16-bit point count (0: what follows are borders, what
// came before were coasts), then per point the change in
// longitude and latitude from the point before, in hundredths of a degree (16-bit, little endian).
// The bytes are zlib-compressed and written in base85.
import { createRequire } from "node:module";
import { deflateSync } from "node:zlib";
const require = createRequire(import.meta.url);
const topo = require("topojson-client");
const world = require("world-atlas/countries-110m.json");

// Coasts first (lines with land on one side only), then an empty line as a divider, then the
// borders between countries: the terminal draws the two differently.
const coasts = topo.mesh(world, world.objects.countries, (a, b) => a === b).coordinates;
const borders = topo.mesh(world, world.objects.countries, (a, b) => a !== b).coordinates;
const lines = [];
for (const line of [...coasts, null, ...borders]) {
  if (line === null) {
    lines.push([]);
    continue;
  }
  let current = [];
  for (let i = 0; i < line.length; i += 1) {
    const p = line[i];
    const q = line[i - 1];
    const jump = q && Math.abs(p[0] - q[0]) > 180;
    const polar = p[1] <= -89 || (q && Math.abs(Math.abs(p[0]) - 180) < 1e-6 && Math.abs(Math.abs(q[0]) - 180) < 1e-6);
    if (jump || polar) {
      if (current.length > 1) lines.push(current);
      current = polar ? [] : [p];
    } else current.push(p);
  }
  if (current.length > 1) lines.push(current);
}
const chunks = [];
for (const line of lines) {
  const buf = Buffer.alloc(2 + line.length * 4);
  buf.writeUInt16LE(line.length, 0);
  let px = 0;
  let py = 0;
  line.forEach((p, i) => {
    const x = Math.round(p[0] * 100);
    const y = Math.round(p[1] * 100);
    buf.writeInt16LE(x - px, 2 + i * 4);
    buf.writeInt16LE(y - py, 4 + i * 4);
    px = x;
    py = y;
  });
  chunks.push(buf);
}
const packed = deflateSync(Buffer.concat(chunks), { level: 9 });
// Python's base64.b85decode alphabet.
const alphabet = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz!#$%&()*+-;<=>?@^_`{|}~";
let out = "";
for (let i = 0; i < packed.length; i += 4) {
  const part = packed.subarray(i, i + 4);
  let value = 0;
  for (let k = 0; k < 4; k += 1) value = value * 256 + (part[k] ?? 0);
  let block = "";
  for (let k = 0; k < 5; k += 1) {
    block = alphabet[value % 85] + block;
    value = Math.floor(value / 85);
  }
  out += block.slice(0, part.length + 1);
}
process.stdout.write(out);
