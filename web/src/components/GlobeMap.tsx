// SPDX-License-Identifier: AGPL-3.0-only
// The globe: NASA satellite imagery, the real day and night line with city lights, countries in
// the news, and military aircraft moving in real time. Everything is served from our own origin.
import { useEffect, useMemo, useRef, useState, type CSSProperties, type ReactNode } from "react";
import { createPortal } from "react-dom";
import * as maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import type { Feature, FeatureCollection } from "geojson";
import { borderLines, landAreas, landOutlines } from "../geo";
import { LANG_INFO, t, type Lang } from "../i18n";
import { IconGlobe, IconMinus, IconPlane, IconPlus, IconRotate, IconX } from "../icons";
import { MERCATOR_MAX_LAT, VEIL, VEIL_RGB, darknessAt, loadLights, paintNight, subsolarPoint } from "../sun";
import type { AircraftFile, Level, Plane, StoriesFile } from "../types";

const RANK: Record<Level, number> = { low: 1, medium: 2, high: 3 };
const BASE = new URL(import.meta.env.BASE_URL, window.location.href).href;
// The worker file is copied by scripts/copy-map-worker.mjs and served from our own origin.
maplibregl.setWorkerUrl(`${BASE}vendor/maplibre/${maplibregl.getVersion()}/maplibre-gl-worker.mjs`);

// Thin bands along the top and bottom edge of the map; the map library stretches whatever touches
// the edge up to the pole, which closes the hole there.
const band = (south: number, north: number): number[][][] => {
  const ring: number[][] = [];
  for (let lon = -180; lon <= 180; lon += 10) ring.push([lon, south]);
  for (let lon = 180; lon >= -180; lon -= 10) ring.push([lon, north]);
  ring.push(ring[0]);
  return [ring];
};
const POLAR_CAPS: FeatureCollection = {
  type: "FeatureCollection",
  features: [
    { type: "Feature", properties: { pole: "n" }, geometry: { type: "Polygon", coordinates: band(84.6, MERCATOR_MAX_LAT) } },
    { type: "Feature", properties: { pole: "s" }, geometry: { type: "Polygon", coordinates: band(-MERCATOR_MAX_LAT, -84.6) } },
  ],
};

const STALE_AIRCRAFT_MS = 7 * 60_000; // the server refreshes every two minutes
const MAX_GUESS_S = 150; // do not move an aircraft further than this past its last report
const EARTH_RADIUS_NM = 3440.065;
const RAD = Math.PI / 180;
const HELICOPTER = /^(H\d|UH|AH|CH|MH|HH|EC\d|AS\d|NH90|A1[0-9]{2}|B4[0-9]{2}|S6[0-9]|S7[0-9]|S9[0-9]|LYNX|MI\d|KA\d|R22|R44|R66|V22|TIGR|PUMA|G2CA)/;

export interface Padding {
  top: number;
  right: number;
  bottom: number;
  left: number;
}
interface Props {
  stories: StoriesFile;
  /** Country code to the intensity level (1-4) of the strongest listed conflict that takes place there. */
  levels: Record<string, number>;
  aircraft: AircraftFile | null;
  lang: Lang;
  selected: string | null;
  /** A country to turn the globe to (a new breaking report). `at` makes repeats count. */
  focus: { code: string; at: number } | null;
  onSelect: (code: string | null) => void;
  padding: Padding;
  info: ReactNode;
  /** True for the placeholder data shipped with the code. */
  sample?: boolean;
  /** Where the numbers (top bar) and the map controls (bottom dock) are placed. */
  slots: { stats: HTMLElement | null; tools: HTMLElement | null };
}

interface Hot {
  code: string;
  count: number;
  rank: number;
  lon: number;
  lat: number;
  n3: number;
  name: string;
}

function hotCountries(stories: StoriesFile, lang: Lang): Hot[] {
  const byCountry = new Map<string, { count: number; rank: number }>();
  for (const story of stories.stories) {
    for (const code of story.countries) {
      const entry = byCountry.get(code) ?? { count: 0, rank: 0 };
      entry.count += story.report_count ?? 1;
      entry.rank = Math.max(entry.rank, RANK[story.priority]);
      byCountry.set(code, entry);
    }
  }
  const list: Hot[] = [];
  for (const [code, entry] of byCountry) {
    const c = stories.countries[code];
    if (!c) continue;
    list.push({ code, ...entry, lon: c.lon, lat: c.lat, n3: Number(c.n3), name: c.names[lang] ?? c.names.en ?? code });
  }
  return list.sort((a, b) => b.rank - a.rank || b.count - a.count);
}

/** Where an aircraft is now, moved on from its last reported position by its speed and heading. */
function guessPosition(p: Plane, nowMs: number, frozen: boolean): [number, number] {
  if (frozen || p.on_ground || !p.speed_kt || p.heading == null || !p.position_time) return [p.lon, p.lat];
  const dt = Math.min(MAX_GUESS_S, Math.max(0, (nowMs - Date.parse(p.position_time)) / 1000));
  if (!Number.isFinite(dt) || dt === 0) return [p.lon, p.lat];
  const dist = ((p.speed_kt * dt) / 3600 / EARTH_RADIUS_NM);
  const lat1 = p.lat * RAD;
  const bearing = p.heading * RAD;
  const lat2 = Math.asin(Math.sin(lat1) * Math.cos(dist) + Math.cos(lat1) * Math.sin(dist) * Math.cos(bearing));
  const lon2 = p.lon * RAD + Math.atan2(Math.sin(bearing) * Math.sin(dist) * Math.cos(lat1), Math.cos(dist) - Math.sin(lat1) * Math.sin(lat2));
  return [((lon2 / RAD + 540) % 360) - 180, lat2 / RAD];
}

function isHelicopter(p: Plane): boolean {
  return p.category === "A7" || HELICOPTER.test(p.type ?? "");
}

function planeFeatures(planes: Plane[], nowMs: number, frozen: boolean): { points: FeatureCollection; trails: FeatureCollection } {
  const points: Feature[] = [];
  const trails: Feature[] = [];
  for (const p of planes) {
    const here = guessPosition(p, nowMs, frozen);
    points.push({
      type: "Feature",
      geometry: { type: "Point", coordinates: here },
      properties: {
        hex: p.hex,
        heading: p.heading ?? 0,
        icon: p.emergency ? "plane-alert" : p.on_ground ? "plane-ground" : isHelicopter(p) ? "heli" : "plane",
      },
    });
    const path = [...(p.track ?? []), here].filter((pt, i, all) => i === 0 || pt[0] !== all[i - 1][0] || pt[1] !== all[i - 1][1]);
    // A trail that jumps across the date line would draw a line around the whole globe.
    if (path.length >= 2 && path.every((pt, i) => i === 0 || Math.abs(pt[0] - path[i - 1][0]) < 90)) {
      trails.push({ type: "Feature", geometry: { type: "LineString", coordinates: path }, properties: { hex: p.hex } });
    }
  }
  return { points: { type: "FeatureCollection", features: points }, trails: { type: "FeatureCollection", features: trails } };
}

function drawIcon(kind: "plane" | "heli", fill: string, edge: string): ImageData {
  const size = 64;
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d")!;
  ctx.lineJoin = "round";
  ctx.lineWidth = 5;
  ctx.strokeStyle = edge;
  ctx.fillStyle = fill;
  ctx.beginPath();
  if (kind === "plane") {
    ctx.moveTo(32, 5);
    ctx.bezierCurveTo(35.5, 10, 36.5, 18, 36.5, 25);
    ctx.lineTo(59, 40);
    ctx.lineTo(59, 46);
    ctx.lineTo(36, 40.5);
    ctx.lineTo(35, 51);
    ctx.lineTo(43, 57);
    ctx.lineTo(43, 60.5);
    ctx.lineTo(32, 58);
    ctx.lineTo(21, 60.5);
    ctx.lineTo(21, 57);
    ctx.lineTo(29, 51);
    ctx.lineTo(28, 40.5);
    ctx.lineTo(5, 46);
    ctx.lineTo(5, 40);
    ctx.lineTo(27.5, 25);
    ctx.bezierCurveTo(27.5, 18, 28.5, 10, 32, 5);
    ctx.closePath();
    ctx.stroke();
    ctx.fill();
  } else {
    ctx.ellipse(32, 27, 8, 14, 0, 0, Math.PI * 2);
    ctx.rect(30, 38, 4, 20);
    ctx.rect(24, 55, 16, 3.5);
    ctx.stroke();
    ctx.fill();
    ctx.lineWidth = 3;
    ctx.strokeStyle = fill;
    ctx.beginPath();
    ctx.moveTo(8, 8);
    ctx.lineTo(56, 46);
    ctx.moveTo(56, 8);
    ctx.lineTo(8, 46);
    ctx.stroke();
  }
  return ctx.getImageData(0, 0, size, size);
}

function remembered(key: string, fallback: boolean): boolean {
  try {
    const value = localStorage.getItem(key);
    return value == null ? fallback : value === "1";
  } catch {
    return fallback;
  }
}
function remember(key: string, value: boolean): void {
  try {
    localStorage.setItem(key, value ? "1" : "0");
  } catch {
    /* a convenience only */
  }
}

export default function GlobeMap({ stories, levels, aircraft, lang, selected, focus, onSelect, padding, info, sample = false, slots }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);
  const [showPlanes, setShowPlanes] = useState(() => remembered("renbode.planes", true));
  const [listOpen, setListOpen] = useState(false);
  const [rotate, setRotate] = useState(() => remembered("renbode.rotate", true));
  const [plane, setPlane] = useState<string | null>(null);
  const [now, setNow] = useState(() => Date.now());
  const select = useRef(onSelect);
  select.current = onSelect;
  const padRef = useRef(padding);
  padRef.current = padding;
  const rotateRef = useRef({ on: rotate, busyUntil: 0, held: false });
  rotateRef.current.on = rotate;
  const markers = useRef(new Map<string, { marker: maplibregl.Marker; el: HTMLButtonElement; hot: Hot }>());
  const hotIds = useRef(new Set<number>());
  const levelIds = useRef(new Set<number>());
  const layoutQueued = useRef(false);
  const starsRef = useRef<HTMLCanvasElement>(null);
  const view = useRef<{ zoomed: boolean; fit?: (animate: boolean) => void; wholeZoom?: () => number }>({ zoomed: false });

  const hot = useMemo(() => hotCountries(stories, lang), [stories, lang]);
  const planes = aircraft?.aircraft ?? [];
  // The built-in sample data has no clock: it is never "lost".
  const stale = aircraft && !sample ? now - Date.parse(aircraft.generated_at) > STALE_AIRCRAFT_MS : false;

  // --- create the map once -------------------------------------------------------------------
  useEffect(() => {
    const container = box.current;
    if (!container) return;
    let cancelled = false;
    let map: maplibregl.Map | null = null;
    let observer: ResizeObserver | null = null;
    let nightTimer = 0;
    let frame = 0;
    const release = () => {
      rotateRef.current.held = false;
    };

    const start = async () => {
      let maxzoom = 5;
      try {
        const res = await fetch(`${BASE}tiles/earth.json`, { cache: "no-cache" });
        if (res.ok) maxzoom = Number((await res.json()).maxzoom) || 5;
      } catch {
        /* the globe still works with the default */
      }
      if (cancelled) return;
      // Night is drawn in two pictures: a soft dark veil, and the city lights in more detail.
      const veilCanvas = document.createElement("canvas");
      veilCanvas.width = veilCanvas.height = 512;
      const lightsCanvas = document.createElement("canvas");
      // A device with little memory gets a smaller lights picture.
      const memory = (navigator as unknown as { deviceMemory?: number }).deviceMemory;
      lightsCanvas.width = lightsCanvas.height = memory !== undefined && memory < 4 ? 1024 : 2048;
      let lights: Uint8Array | null = null;
      paintNight(veilCanvas, null, new Date());

      try {
        map = new maplibregl.Map({
          container,
          center: [38, 22],
          zoom: 1.4,
          maxZoom: Math.min(8, maxzoom + 1.2),
          renderWorldCopies: false,
          dragRotate: false,
          pitchWithRotate: false,
          touchPitch: false,
          attributionControl: false,
          style: {
            version: 8,
            projection: { type: "globe" },
            sky: { "atmosphere-blend": ["interpolate", ["linear"], ["zoom"], 0, 0.6, 4.5, 0.6, 7, 0] },
            light: { anchor: "map", position: [1.5, 90, 80] },
            sources: {
              earth: {
                type: "raster",
                tiles: [`${BASE}tiles/earth/{z}/{x}/{y}.jpeg`],
                tileSize: 256,
                maxzoom,
                attribution: "NASA Earth Observatory",
              },
              land: { type: "geojson", data: landAreas },
              outlines: { type: "geojson", data: landOutlines },
              borders: { type: "geojson", data: borderLines },
              caps: { type: "geojson", data: POLAR_CAPS },
              trails: { type: "geojson", data: { type: "FeatureCollection", features: [] } },
              planes: { type: "geojson", data: { type: "FeatureCollection", features: [] } },
            },
            layers: [
              { id: "sea", type: "background", paint: { "background-color": "#0b111e" } },
              {
                id: "earth", type: "raster", source: "earth",
                paint: { "raster-fade-duration": 200, "raster-contrast": 0.12, "raster-saturation": 0.14 },
              },
              {
                id: "hot-fill", type: "fill", source: "land",
                paint: {
                  // Colour says how intense a conflict is (level 1-4, from the server). A country that
                  // is only in the news, in no listed conflict, gets a faint grey.
                  "fill-color": ["match", ["coalesce", ["feature-state", "level"], 0], 4, "#ef4444", 3, "#ef4444", 2, "#f59e0b", 1, "#06b6d4", "#94a3b8"],
                  "fill-opacity": ["match", ["coalesce", ["feature-state", "level"], 0], 4, 0.42, 3, 0.3, 2, 0.24, 1, 0.16, ["case", [">", ["coalesce", ["feature-state", "rank"], 0], 0], 0.12, 0]],
                },
              },
              {
                id: "borders", type: "line", source: "borders",
                paint: {
                  "line-color": "#ffffff",
                  "line-opacity": ["interpolate", ["linear"], ["zoom"], 1, 0.16, 5, 0.34],
                  "line-width": ["interpolate", ["linear"], ["zoom"], 1, 0.4, 6, 1],
                },
              },
              {
                id: "hot-line", type: "line", source: "outlines",
                paint: {
                  "line-color": ["match", ["coalesce", ["feature-state", "level"], 0], 4, "#ef4444", 3, "#ef4444", 2, "#f59e0b", 1, "#06b6d4", "#94a3b8"],
                  "line-opacity": ["case", [">", ["coalesce", ["feature-state", "level"], 0], 0], 0.95, [">", ["coalesce", ["feature-state", "rank"], 0], 0], 0.55, 0],
                  "line-width": ["interpolate", ["linear"], ["zoom"], 1, 0.9, 6, 2],
                },
              },
              {
                id: "trails", type: "line", source: "trails",
                layout: { "line-cap": "round", "line-join": "round" },
                paint: { "line-color": "#06b6d4", "line-opacity": 0.5, "line-width": ["interpolate", ["linear"], ["zoom"], 1, 0.8, 6, 1.8] },
              },
              {
                id: "plane-ring", type: "circle", source: "planes", filter: ["==", ["get", "hex"], ""],
                paint: { "circle-radius": 15, "circle-color": "rgba(6,182,212,0.14)", "circle-stroke-color": "#06b6d4", "circle-stroke-width": 1.5 },
              },
              {
                id: "planes", type: "symbol", source: "planes",
                layout: {
                  "icon-image": ["get", "icon"],
                  "icon-size": ["interpolate", ["linear"], ["zoom"], 1, 0.34, 4, 0.5, 7, 0.72],
                  "icon-rotate": ["get", "heading"],
                  "icon-rotation-alignment": "map",
                  "icon-allow-overlap": true,
                  "icon-ignore-placement": true,
                },
              },
            ],
          },
        });
      } catch {
        setFailed(true);
        return;
      }
      const m = map;
      mapRef.current = m;
      // For looking into the map from the browser console: localStorage["renbode.debug"] = "1".
      if (remembered("renbode.debug", false)) (window as unknown as { renbodeMap?: maplibregl.Map }).renbodeMap = m;
      m.addImage("plane", drawIcon("plane", "#22d3ee", "#04202b"), { pixelRatio: 2 });
      m.addImage("plane-ground", drawIcon("plane", "#94a3b8", "#0b111e"), { pixelRatio: 2 });
      m.addImage("plane-alert", drawIcon("plane", "#ef4444", "#2b0803"), { pixelRatio: 2 });
      m.addImage("heli", drawIcon("heli", "#22d3ee", "#04202b"), { pixelRatio: 2 });

      // Size the globe to the part of the box that the panel leaves free. On a phone the free
      // part is a low strip, so the globe may run on behind the panel instead of shrinking to it.
      const wholeZoom = () => {
        const pad = padRef.current;
        const w = Math.max(160, container.clientWidth - pad.left - pad.right);
        const h = Math.max(160, container.clientHeight - pad.top - pad.bottom);
        const size = Math.min(0.88 * w, (container.clientWidth < 900 ? 1.4 : 0.92) * h);
        return Math.log2(size / 130);
      };
      const fit = (animate: boolean) => {
        const pad = padRef.current;
        const zoom = wholeZoom();
        m.setMinZoom(Math.max(0.3, zoom - 0.6));
        const keep = view.current.zoomed; // someone who zoomed in keeps their zoom
        if (animate) m.easeTo({ padding: pad, ...(keep ? {} : { zoom }), duration: 350 });
        else m.jumpTo({ padding: pad, ...(keep ? {} : { zoom }) });
      };
      fit(false);
      view.current.fit = fit;
      view.current.wholeZoom = wholeZoom;

      const sunlight = () => {
        // The glow of the atmosphere sits on the sunlit side. Angles are for a light fixed to the map.
        // The library wants the light as distance, compass angle and tilt in a frame fixed to the
        // Earth (y to the north pole, z to 0°E 0°N), pointing away from the sun.
        const sun = subsolarPoint(new Date());
        const lon = sun.lon * RAD;
        const lat = sun.lat * RAD;
        const polar = Math.acos(-Math.cos(lon) * Math.cos(lat)) / RAD;
        const azimuth = Math.atan2(-Math.sin(lat), -Math.sin(lon) * Math.cos(lat)) / RAD - 90;
        m.setLight({ anchor: "map", position: [1.5, ((azimuth % 360) + 360) % 360, polar] });
      };
      const WORLD = [[-180, MERCATOR_MAX_LAT], [180, MERCATOR_MAX_LAT], [180, -MERCATOR_MAX_LAT], [-180, -MERCATOR_MAX_LAT]];
      const refreshCanvas = (id: string) => {
        const source = m.getSource(id) as maplibregl.CanvasSource | undefined;
        if (!source) return;
        source.play();
        m.triggerRepaint();
        window.setTimeout(() => source.pause(), 200);
      };
      // The map pictures stop at 85° north and south. The caps beyond take one colour each: the
      // satellite picture's own colour there, darkened by the night like everything else.
      const capColour = (base: [number, number, number], lat: number) => {
        const date = new Date();
        let dark = 0;
        for (let lon = -180; lon < 180; lon += 30) dark += darknessAt(lat, lon, date) / 12;
        const veil = VEIL * dark;
        return `rgb(${base.map((value, i) => Math.round(value * (1 - veil) + VEIL_RGB[i] * veil)).join(",")})`;
      };
      const repaintNight = () => {
        const date = new Date();
        paintNight(veilCanvas, null, date);
        refreshCanvas("veil");
        if (lights) {
          paintNight(lightsCanvas, lights, date);
          refreshCanvas("lights");
        }
        if (m.getLayer("caps")) {
          m.setPaintProperty("caps", "fill-color", ["match", ["get", "pole"], "n", capColour([14, 37, 78], 87.5), capColour([234, 235, 235], -87.5)]);
        }
        sunlight();
      };

      m.on("load", () => {
        if (cancelled) return;
        m.addSource("veil", { type: "canvas", canvas: veilCanvas, animate: false, coordinates: WORLD } as never);
        m.addSource("lights", { type: "canvas", canvas: lightsCanvas, animate: false, coordinates: WORLD } as never);
        m.addLayer({ id: "veil", type: "raster", source: "veil", paint: { "raster-fade-duration": 0 } }, "hot-fill");
        m.addLayer(
          {
            id: "lights", type: "raster", source: "lights",
            // Seen from far away the lights are crisp; close up there is less detail than the
            // satellite picture has, so they dim into a glow.
            paint: { "raster-fade-duration": 0, "raster-opacity": ["interpolate", ["linear"], ["zoom"], 3, 1, 6, 0.5] },
          },
          "hot-fill",
        );
        m.addLayer({ id: "caps", type: "fill", source: "caps", paint: { "fill-color": "#0e254e", "fill-antialias": false } }, "hot-fill");
        // The highest level is hatched as well as coloured, so it stands out without relying on colour alone.
        const hatch = document.createElement("canvas");
        hatch.width = hatch.height = 16;
        const pen = hatch.getContext("2d");
        if (pen) {
          pen.strokeStyle = "rgba(255, 255, 255, 0.9)";
          pen.lineWidth = 2;
          for (const shift of [-16, 0, 16]) {
            pen.beginPath();
            pen.moveTo(shift, 16);
            pen.lineTo(shift + 16, 0);
            pen.stroke();
          }
          m.addImage("hatch", pen.getImageData(0, 0, 16, 16));
          m.addLayer(
            { id: "hot-hatch", type: "fill", source: "land", paint: { "fill-pattern": "hatch", "fill-opacity": ["case", ["==", ["coalesce", ["feature-state", "level"], 0], 4], 0.5, 0] } },
            "borders",
          );
        }
        repaintNight();
        setReady(true);
        void loadLights(`${BASE}earth/lights.webp`, lightsCanvas.width)
          .then((data) => {
            lights = data;
            if (!cancelled) repaintNight();
          })
          .catch(() => undefined);
        nightTimer = window.setInterval(repaintNight, 3 * 60_000);
      });

      m.on("click", "planes", (e) => {
        const hex = e.features?.[0]?.properties?.hex;
        if (typeof hex === "string") setPlane(hex);
      });
      m.on("mouseenter", "planes", () => (m.getCanvas().style.cursor = "pointer"));
      m.on("mouseleave", "planes", () => (m.getCanvas().style.cursor = ""));
      const touched = () => {
        rotateRef.current.busyUntil = Date.now() + 40_000;
      };
      m.on("dragstart", touched);
      m.on("zoomstart", (e) => {
        if ((e as { originalEvent?: unknown }).originalEvent) {
          touched();
          view.current.zoomed = true;
        }
      });
      container.addEventListener("pointerdown", () => { rotateRef.current.held = true; touched(); });
      window.addEventListener("pointerup", release);
      window.addEventListener("pointercancel", release);
      m.on("move", () => {
        if (layoutQueued.current) return;
        layoutQueued.current = true;
        requestAnimationFrame(() => {
          layoutQueued.current = false;
          layoutLabels();
        });
      });

      // Slow turn while nobody is touching the globe.
      const reduce = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
      let last = performance.now();
      const spin = (time: number) => {
        frame = requestAnimationFrame(spin);
        const dt = Math.min(0.1, (time - last) / 1000);
        last = time;
        const r = rotateRef.current;
        if (reduce || !r.on || r.held || document.hidden || Date.now() < r.busyUntil || m.isMoving() || m.getZoom() > 3.2) return;
        const c = m.getCenter();
        m.jumpTo({ center: [c.lng + 1.1 * dt, c.lat] });
      };
      frame = requestAnimationFrame(spin);

      observer = new ResizeObserver(() => {
        m.resize();
        fit(false);
      });
      observer.observe(container);
    };

    // Keeps labels of neighbouring countries from sitting on top of each other.
    const layoutLabels = () => {
      const placed: { x: number; y: number; w: number; h: number }[] = [];
      const m = mapRef.current;
      if (!m) return;
      for (const { el, hot: h } of [...markers.current.values()].sort((a, b) => b.hot.rank - a.hot.rank || b.hot.count - a.hot.count)) {
        const hidden = Number(el.style.opacity || "1") < 0.5;
        el.classList.toggle("hot-behind", hidden);
        if (hidden) continue;
        const p = m.project([h.lon, h.lat]);
        const label = el.querySelector<HTMLElement>(".hot-label");
        const w = (label?.offsetWidth ?? 60) + 22;
        const rect = { x: p.x - 8, y: p.y - 12, w, h: 24 };
        const clash = placed.some((r) => rect.x < r.x + r.w && rect.x + rect.w > r.x && rect.y < r.y + r.h && rect.y + rect.h > r.y);
        el.classList.toggle("hot-quiet", clash);
        if (!clash) placed.push(rect);
      }
    };
    (box.current as unknown as { __layout?: () => void }).__layout = layoutLabels;

    void start();
    return () => {
      cancelled = true;
      window.clearInterval(nightTimer);
      cancelAnimationFrame(frame);
      window.removeEventListener("pointerup", release);
      window.removeEventListener("pointercancel", release);
      observer?.disconnect();
      markers.current.forEach(({ marker }) => marker.remove());
      markers.current.clear();
      hotIds.current.clear();
      levelIds.current.clear();
      mapRef.current = null;
      map?.remove();
    };
  }, []);

  // --- stars behind the globe: fixed points, drawn once per size -----------------------------
  useEffect(() => {
    const canvas = starsRef.current;
    if (!canvas) return;
    const draw = () => {
      const ratio = Math.min(2, window.devicePixelRatio || 1);
      const w = canvas.clientWidth;
      const h = canvas.clientHeight;
      canvas.width = Math.round(w * ratio);
      canvas.height = Math.round(h * ratio);
      const ctx = canvas.getContext("2d");
      if (!ctx) return;
      ctx.scale(ratio, ratio);
      let seed = 20261230; // the same sky on every visit
      const random = () => {
        seed = (seed * 1664525 + 1013904223) >>> 0;
        return seed / 4294967296;
      };
      const count = Math.round((w * h) / 2600);
      for (let i = 0; i < count; i += 1) {
        const bright = random() ** 3;
        const tint = random();
        ctx.globalAlpha = 0.25 + 0.75 * bright;
        ctx.fillStyle = tint < 0.15 ? "#ffd9b0" : tint < 0.35 ? "#cfe0ff" : "#ffffff";
        ctx.beginPath();
        ctx.arc(random() * w, random() * h, 0.35 + bright * 1.1, 0, Math.PI * 2);
        ctx.fill();
      }
    };
    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(canvas);
    return () => observer.disconnect();
  }, []);

  // --- clock for aircraft movement and data age --------------------------------------------
  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  // --- padding follows the panel --------------------------------------------------------------
  useEffect(() => {
    if (ready) view.current.fit?.(true);
  }, [ready, padding.top, padding.right, padding.bottom, padding.left]);

  // --- countries in the news ------------------------------------------------------------------
  useEffect(() => {
    const m = mapRef.current;
    if (!ready || !m) return;
    const next = new Set<number>();
    for (const h of hot) {
      if (!Number.isFinite(h.n3)) continue;
      next.add(h.n3);
      for (const source of ["land", "outlines"]) m.setFeatureState({ source, id: h.n3 }, { rank: h.rank });
    }
    for (const id of hotIds.current) {
      if (!next.has(id)) for (const source of ["land", "outlines"]) m.setFeatureState({ source, id }, { rank: 0 });
    }
    hotIds.current = next;

    const seen = new Set<string>();
    for (const h of hot) {
      seen.add(h.code);
      let entry = markers.current.get(h.code);
      if (!entry) {
        const el = document.createElement("button");
        el.type = "button";
        el.innerHTML = '<i class="hot-ring"></i><i class="hot-dot"></i><span class="hot-label"><span class="hot-name" dir="auto"></span><b></b></span>';
        el.addEventListener("click", (event) => {
          event.stopPropagation();
          select.current(h.code);
        });
        const marker = new maplibregl.Marker({ element: el, anchor: "left", offset: [-5, 0], opacityWhenCovered: "0" })
          .setLngLat([h.lon, h.lat])
          .addTo(m);
        entry = { marker, el, hot: h };
        markers.current.set(h.code, entry);
      }
      entry.hot = h;
      // The map library keeps its own classes on this element, so only ours are touched.
      entry.el.classList.add("hot");
      entry.el.dataset.rank = String(h.rank);
      entry.el.classList.toggle("hot-selected", selected === h.code);
      entry.el.querySelector(".hot-name")!.textContent = h.name;
      entry.el.querySelector("b")!.textContent = String(h.count);
      entry.el.setAttribute("aria-label", `${h.name}: ${h.count}`);
    }
    for (const [code, entry] of markers.current) {
      if (!seen.has(code)) {
        entry.marker.remove();
        markers.current.delete(code);
      }
    }
    requestAnimationFrame(() => (box.current as unknown as { __layout?: () => void } | null)?.__layout?.());
  }, [ready, hot, selected]);

  // --- how intense the listed conflicts are ---------------------------------------------------
  useEffect(() => {
    const m = mapRef.current;
    if (!ready || !m) return;
    const next = new Set<number>();
    for (const [code, level] of Object.entries(levels)) {
      const id = Number(stories.countries[code]?.n3);
      if (!Number.isFinite(id) || id <= 0 || level <= 0) continue;
      next.add(id);
      for (const source of ["land", "outlines"]) m.setFeatureState({ source, id }, { level });
    }
    for (const id of levelIds.current) {
      if (!next.has(id)) for (const source of ["land", "outlines"]) m.setFeatureState({ source, id }, { level: 0 });
    }
    levelIds.current = next;
  }, [ready, levels, stories]);

  // --- turn to a selected country or to a breaking report -----------------------------------
  useEffect(() => {
    const m = mapRef.current;
    const country = selected ? stories.countries[selected] : undefined;
    if (!ready || !m || !country) return;
    rotateRef.current.busyUntil = Date.now() + 60_000;
    view.current.zoomed = true;
    m.easeTo({ center: [country.lon, country.lat], zoom: Math.max(m.getZoom(), 2.6), duration: 1100 });
  }, [ready, selected]); // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    const m = mapRef.current;
    const country = focus ? stories.countries[focus.code] : undefined;
    if (!ready || !m || !country) return;
    rotateRef.current.busyUntil = Date.now() + 45_000;
    m.easeTo({ center: [country.lon, country.lat], duration: 1600 });
    const entry = markers.current.get(focus!.code);
    entry?.el.classList.add("hot-flash");
    const timer = window.setTimeout(() => entry?.el.classList.remove("hot-flash"), 9000);
    return () => window.clearTimeout(timer);
  }, [ready, focus]); // eslint-disable-line react-hooks/exhaustive-deps

  // --- aircraft: redrawn every second so they move between the server's updates -------------
  useEffect(() => {
    const m = mapRef.current;
    if (!ready || !m) return;
    const data = planeFeatures(showPlanes ? planes : [], now, stale);
    (m.getSource("planes") as maplibregl.GeoJSONSource | undefined)?.setData(data.points);
    (m.getSource("trails") as maplibregl.GeoJSONSource | undefined)?.setData(data.trails);
  }, [ready, planes, showPlanes, now, stale]);
  useEffect(() => {
    const m = mapRef.current;
    if (!ready || !m) return;
    m.setPaintProperty("planes", "icon-opacity", stale ? 0.35 : 1);
    m.setPaintProperty("trails", "line-opacity", stale ? 0.15 : 0.5);
  }, [ready, stale]);

  useEffect(() => {
    const m = mapRef.current;
    if (ready && m) m.setFilter("plane-ring", ["==", ["get", "hex"], showPlanes && plane ? plane : ""]);
  }, [ready, plane, showPlanes]);

  const chosen = plane ? planes.find((p) => p.hex === plane) ?? null : null;
  const number = (value: number, digits = 0) => new Intl.NumberFormat(LANG_INFO[lang].bcp47, { maximumFractionDigits: digits }).format(value);
  const flyToPlane = (p: Plane) => {
    setPlane(p.hex);
    if (window.innerWidth < 900) setListOpen(false); // on a phone the details take the list's place
    view.current.zoomed = true;
    rotateRef.current.busyUntil = Date.now() + 60_000;
    mapRef.current?.easeTo({ center: guessPosition(p, Date.now(), stale), zoom: Math.max(mapRef.current.getZoom(), 4), duration: 1200 });
  };
  const zoomBy = (delta: number) => {
    rotateRef.current.busyUntil = Date.now() + 40_000;
    view.current.zoomed = true;
    mapRef.current?.easeTo({ zoom: mapRef.current.getZoom() + delta, duration: 300 });
  };
  const whole = () => {
    select.current(null);
    setPlane(null);
    const m = mapRef.current;
    if (!m || !view.current.wholeZoom) return;
    view.current.zoomed = false;
    m.easeTo({ zoom: view.current.wholeZoom(), center: [m.getCenter().lng, 22], duration: 900 });
    rotateRef.current.busyUntil = 0;
  };
  const sorted = useMemo(
    () => [...planes].sort((a, b) => Number(Boolean(b.emergency)) - Number(Boolean(a.emergency)) || (a.callsign || "~").localeCompare(b.callsign || "~")),
    [planes],
  );
  const breaking = stories.stories.filter((s) => s.priority === "high").length;

  return (
    <div
      className="globe"
      style={{
        "--pad-top": `${padding.top}px`, "--pad-bottom": `${padding.bottom}px`, "--pad-side": `${Math.max(padding.left, padding.right)}px`,
      } as CSSProperties}
    >
      <canvas className="stars" ref={starsRef} aria-hidden="true" />
      <div ref={box} className="globe-canvas" />
      {failed && <p className="globe-failed">{t(lang, "mapFailed")}</p>}

      {slots.stats && createPortal(
        <>
          <div className="stat stat-breaking" data-zero={breaking === 0}>
            <b>{number(breaking)}</b>
            <span>{t(lang, "breaking")}</span>
          </div>
          <div className="stat">
            <b>{number(stories.stories.length)}</b>
            <span>{t(lang, "events")}</span>
          </div>
          <button
            type="button" className={`stat stat-planes${stale ? " stat-lost" : ""}`} aria-expanded={listOpen}
            onClick={() => setListOpen((open) => !open)}
          >
            <b><IconPlane /> {aircraft ? number(planes.length) : "–"}</b>
            <span>{stale ? t(lang, "signalLost") : t(lang, "aircraft")}</span>
          </button>
        </>,
        slots.stats,
      )}

      {listOpen && (
        <section className="hud planes-list" aria-label={t(lang, "aircraft")}>
          <header>
            <label className="switch">
              <input
                type="checkbox" checked={showPlanes}
                onChange={(e) => { setShowPlanes(e.target.checked); remember("renbode.planes", e.target.checked); }}
              />
              <span>{t(lang, "aircraftOnMap")}</span>
            </label>
            <button type="button" className="icon-btn" aria-label={t(lang, "close")} onClick={() => setListOpen(false)}><IconX /></button>
          </header>
          {stale && <p className="lost">{t(lang, "signalLost")}</p>}
          <ul>
            {sorted.slice(0, 300).map((p) => (
              <li key={p.hex}>
                <button type="button" className={p.hex === plane ? "on" : ""} onClick={() => flyToPlane(p)}>
                  <b>{p.callsign || p.hex.toUpperCase()}</b>
                  <span>{p.type || "—"}</span>
                  <span className="num">
                    {p.on_ground ? t(lang, "ground") : p.altitude_ft != null ? `${number(p.altitude_ft)} ft` : "—"}
                  </span>
                </button>
              </li>
            ))}
          </ul>
          {planes.length === 0 && <p className="lost">{t(lang, "noReports")}</p>}
        </section>
      )}

      {chosen && (
        <section className="hud plane-card" aria-live="polite">
          <header>
            <b>{chosen.callsign || chosen.hex.toUpperCase()}</b>
            {chosen.emergency && <span className="tag">{t(lang, "emergency")} {chosen.emergency}</span>}
            <button type="button" className="icon-btn" aria-label={t(lang, "close")} onClick={() => setPlane(null)}><IconX /></button>
          </header>
          <p className="plane-type">{[chosen.type, chosen.description].filter(Boolean).join(" · ") || "—"}</p>
          <dl>
            <div><dt>{t(lang, "altitude")}</dt><dd>{chosen.on_ground ? t(lang, "ground") : chosen.altitude_ft != null ? `${number(chosen.altitude_ft)} ft` : "—"}</dd></div>
            <div><dt>{t(lang, "speed")}</dt><dd>{chosen.speed_kt != null ? `${number(chosen.speed_kt)} kt` : "—"}</dd></div>
            <div><dt>{t(lang, "heading")}</dt><dd>{chosen.heading != null ? `${number(chosen.heading)}°` : "—"}</dd></div>
            <div>
              <dt>{t(lang, "positionAge")}</dt>
              <dd>{chosen.position_time ? `${number(Math.max(0, Math.round((now - Date.parse(chosen.position_time)) / 1000)))} s` : "—"}</dd>
            </div>
            {chosen.registration && <div><dt>{t(lang, "registration")}</dt><dd>{chosen.registration}</dd></div>}
            {chosen.operator && <div><dt>{t(lang, "operator")}</dt><dd>{chosen.operator}</dd></div>}
          </dl>
        </section>
      )}

      {slots.tools && createPortal(
        <>
          <button
            type="button" className="icon-btn" aria-pressed={showPlanes} aria-label={t(lang, "aircraftOnMap")} title={t(lang, "aircraftOnMap")}
            onClick={() => { setShowPlanes(!showPlanes); remember("renbode.planes", !showPlanes); }}
          >
            <IconPlane />
          </button>
          <button
            type="button" className="icon-btn" aria-pressed={rotate} aria-label={t(lang, "rotate")} title={t(lang, "rotate")}
            onClick={() => { const next = !rotate; setRotate(next); remember("renbode.rotate", next); rotateRef.current.busyUntil = 0; }}
          >
            <IconRotate />
          </button>
          <button type="button" className="icon-btn" aria-label={t(lang, "resetView")} title={t(lang, "resetView")} onClick={whole}><IconGlobe /></button>
          <button type="button" className="icon-btn zoom-btn" aria-label={t(lang, "zoomIn")} title={t(lang, "zoomIn")} onClick={() => zoomBy(0.8)}><IconPlus /></button>
          <button type="button" className="icon-btn zoom-btn" aria-label={t(lang, "zoomOut")} title={t(lang, "zoomOut")} onClick={() => zoomBy(-0.8)}><IconMinus /></button>
          {info}
        </>,
        slots.tools,
      )}
    </div>
  );
}
