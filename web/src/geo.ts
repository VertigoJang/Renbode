// SPDX-License-Identifier: AGPL-3.0-only
// Country shapes for the globe. Natural Earth draws Russia, Fiji and Antarctica straight across the
// 180° meridian; left alone, such a shape is painted as a band around the whole planet.
import { feature, mesh } from "topojson-client";
import type { Feature, FeatureCollection, MultiLineString, MultiPolygon, Position } from "geojson";
import worldTopo from "world-atlas/countries-50m.json";

type Ring = Position[];

/** Makes longitudes continuous along a ring (…179, 181, 183… instead of …179, -179, -177…). */
function unwrap(ring: Ring): Ring {
  let offset = 0;
  return ring.map((point, i) => {
    if (i > 0) {
      const step = point[0] - ring[i - 1][0];
      if (step > 180) offset -= 360;
      else if (step < -180) offset += 360;
    }
    return [point[0] + offset, point[1]];
  });
}

/** Keeps the part of a ring on one side of a meridian (Sutherland–Hodgman). */
function clip(ring: Ring, meridian: number, keepWest: boolean): Ring {
  const inside = (p: Position) => (keepWest ? p[0] <= meridian : p[0] >= meridian);
  const out: Ring = [];
  for (let i = 0; i < ring.length - 1; i += 1) {
    const a = ring[i];
    const b = ring[i + 1];
    const aIn = inside(a);
    const bIn = inside(b);
    if (aIn) out.push(a);
    if (aIn !== bIn) {
      const t = (meridian - a[0]) / (b[0] - a[0]);
      out.push([meridian, a[1] + t * (b[1] - a[1])]);
    }
  }
  if (out.length < 3) return [];
  out.push(out[0]);
  return out;
}

function splitPolygon(rings: Ring[]): Ring[][] {
  const outer = unwrap(rings[0]);
  let min = Infinity;
  let max = -Infinity;
  for (const p of outer) {
    if (p[0] < min) min = p[0];
    if (p[0] > max) max = p[0];
  }
  if (min >= -180 && max <= 180) return [[outer, ...rings.slice(1)]];
  const parts: Ring[][] = [];
  const meridian = max > 180 ? 180 : -180;
  const main = clip(outer, meridian, max > 180);
  const rest = clip(outer, meridian, !(max > 180)).map((p) => [p[0] + (max > 180 ? -360 : 360), p[1]]);
  if (main.length) parts.push([main, ...rings.slice(1)]);
  if (rest.length) parts.push([rest]);
  return parts;
}

/** Breaks a ring into lines wherever it jumps across the 180° meridian or runs along the pole. */
function ringToLines(ring: Ring): Ring[] {
  const lines: Ring[] = [];
  let current: Ring = [];
  for (let i = 0; i < ring.length; i += 1) {
    const point = ring[i];
    const prev = ring[i - 1];
    const jump = prev && Math.abs(point[0] - prev[0]) > 180;
    const polar = point[1] <= -89 || (prev && Math.abs(Math.abs(point[0]) - 180) < 1e-6 && Math.abs(Math.abs(prev[0]) - 180) < 1e-6);
    if (jump || polar) {
      if (current.length > 1) lines.push(current);
      current = polar ? [] : [point];
    } else {
      current.push(point);
    }
  }
  if (current.length > 1) lines.push(current);
  return lines;
}

const topo = worldTopo as never;
const countries = (worldTopo as unknown as { objects: { countries: never } }).objects.countries;
const raw = feature(topo, countries) as unknown as FeatureCollection<MultiPolygon | import("geojson").Polygon, { name: string }>;

/** Country areas, for colouring. Feature ids are ISO numeric codes as numbers. */
export const landAreas: FeatureCollection<MultiPolygon> = {
  type: "FeatureCollection",
  features: raw.features.map((f) => {
    const polygons = f.geometry.type === "Polygon" ? [f.geometry.coordinates] : f.geometry.coordinates;
    return {
      type: "Feature",
      id: Number(f.id),
      properties: {},
      geometry: { type: "MultiPolygon", coordinates: polygons.flatMap((rings) => splitPolygon(rings as Ring[])) },
    } satisfies Feature<MultiPolygon>;
  }),
};

/** Each country's outline as lines, for highlighting one country. */
export const landOutlines: FeatureCollection<MultiLineString> = {
  type: "FeatureCollection",
  features: raw.features.map((f) => {
    const polygons = f.geometry.type === "Polygon" ? [f.geometry.coordinates] : f.geometry.coordinates;
    return {
      type: "Feature",
      id: Number(f.id),
      properties: {},
      geometry: { type: "MultiLineString", coordinates: polygons.flatMap((rings) => (rings as Ring[]).flatMap(ringToLines)) },
    } satisfies Feature<MultiLineString>;
  }),
};

/** Every border and coast once, for the thin lines over the satellite picture. */
export const borderLines: Feature<MultiLineString> = {
  type: "Feature",
  properties: {},
  geometry: { type: "MultiLineString", coordinates: (mesh(topo, countries) as MultiLineString).coordinates.flatMap((line) => ringToLines(line as Ring)) },
};
