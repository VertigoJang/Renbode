// SPDX-License-Identifier: AGPL-3.0-only
// The globe. Land comes from Natural Earth data bundled with the app, so no map server is contacted.
import { useEffect, useRef, useState } from "react";
import * as maplibregl from "maplibre-gl";
import "maplibre-gl/dist/maplibre-gl.css";
import { feature } from "topojson-client";
import type { FeatureCollection, Geometry } from "geojson";
import worldTopo from "world-atlas/countries-110m.json";
import type { Level, Plane, StoriesFile } from "../types";

const RANK: Record<Level, number> = { low: 1, medium: 2, high: 3 };
// The worker file is copied by scripts/copy-map-worker.mjs and served from our own origin.
maplibregl.setWorkerUrl(
  new URL(`${import.meta.env.BASE_URL}vendor/maplibre/${maplibregl.getVersion()}/maplibre-gl-worker.mjs`, window.location.href).href,
);
const land = feature(
  worldTopo as never,
  (worldTopo as unknown as { objects: { countries: never } }).objects.countries,
) as unknown as FeatureCollection<Geometry, { name: string }>;

interface Props {
  stories: StoriesFile;
  planes: Plane[];
  showPlanes: boolean;
  selected: string | null;
  onSelect: (code: string | null) => void;
  failedText: string;
}

function storyPoints(stories: StoriesFile): FeatureCollection {
  const byCountry = new Map<string, { count: number; rank: number }>();
  for (const story of stories.stories) {
    for (const code of story.countries) {
      const entry = byCountry.get(code) ?? { count: 0, rank: 0 };
      entry.count += 1;
      entry.rank = Math.max(entry.rank, RANK[story.priority]);
      byCountry.set(code, entry);
    }
  }
  return {
    type: "FeatureCollection",
    features: [...byCountry].flatMap(([code, entry]) => {
      const country = stories.countries[code];
      if (!country) return [];
      return [{
        type: "Feature" as const,
        geometry: { type: "Point" as const, coordinates: [country.lon, country.lat] },
        properties: { code, count: entry.count, rank: entry.rank, n3: country.n3 },
      }];
    }),
  };
}

function landWithHeat(points: FeatureCollection): FeatureCollection {
  const heat = new Map<string, number>();
  for (const f of points.features) heat.set(String(f.properties?.n3), Number(f.properties?.rank));
  return {
    type: "FeatureCollection",
    features: land.features.map((f) => ({ ...f, properties: { ...f.properties, rank: heat.get(String(f.id)) ?? 0 } })),
  };
}

function planePoints(planes: Plane[]): FeatureCollection {
  return {
    type: "FeatureCollection",
    features: planes.map((p) => ({
      type: "Feature" as const,
      geometry: { type: "Point" as const, coordinates: [p.lon, p.lat] },
      properties: { label: [p.callsign || p.hex, p.type, p.on_ground ? "GND" : p.altitude_ft != null ? `${p.altitude_ft} ft` : ""].filter(Boolean).join(" · ") },
    })),
  };
}

export default function GlobeMap({ stories, planes, showPlanes, selected, onSelect, failedText }: Props) {
  const box = useRef<HTMLDivElement>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const ready = useRef(false);
  const pending = useRef<(() => void) | null>(null);
  const [failed, setFailed] = useState(false);
  const select = useRef(onSelect);
  select.current = onSelect;

  useEffect(() => {
    if (!box.current) return;
    let map: maplibregl.Map;
    try {
      map = new maplibregl.Map({
        container: box.current,
        center: [25, 25],
        zoom: 1.3,
        maxZoom: 6,
        attributionControl: { compact: true, customAttribution: "Natural Earth · adsb.lol (ODbL)" },
        style: {
          version: 8,
          projection: { type: "globe" },
          sources: {
            land: { type: "geojson", data: land },
            stories: { type: "geojson", data: { type: "FeatureCollection", features: [] } },
            planes: { type: "geojson", data: { type: "FeatureCollection", features: [] } },
          },
          layers: [
            { id: "ocean", type: "background", paint: { "background-color": "#0a1830" } },
            {
              id: "land", type: "fill", source: "land",
              paint: { "fill-color": ["match", ["get", "rank"], 3, "#6e2f24", 2, "#5c4a1f", 1, "#27425f", "#1a2940"] },
            },
            { id: "borders", type: "line", source: "land", paint: { "line-color": "#34496a", "line-width": 0.6 } },
            {
              id: "story-halo", type: "circle", source: "stories",
              paint: {
                "circle-radius": ["+", 9, ["*", 3, ["min", ["get", "count"], 6]]],
                "circle-color": ["match", ["get", "rank"], 3, "#ff6b4a", 2, "#f5b942", "#7fa6c9"],
                "circle-opacity": 0.22,
              },
            },
            {
              id: "story-dot", type: "circle", source: "stories",
              paint: {
                "circle-radius": 5,
                "circle-color": ["match", ["get", "rank"], 3, "#ff6b4a", 2, "#f5b942", "#7fa6c9"],
                "circle-stroke-color": "#0a1830", "circle-stroke-width": 1.5,
              },
            },
            {
              id: "story-selected", type: "circle", source: "stories", filter: ["==", ["get", "code"], ""],
              paint: { "circle-radius": 13, "circle-color": "rgba(0,0,0,0)", "circle-stroke-color": "#ffffff", "circle-stroke-width": 2 },
            },
            {
              id: "planes", type: "circle", source: "planes",
              paint: { "circle-radius": 3.5, "circle-color": "#5eead4", "circle-stroke-color": "#06352f", "circle-stroke-width": 1 },
            },
          ],
        },
      });
    } catch {
      setFailed(true);
      return;
    }
    mapRef.current = map;
    // Size the globe to the box: about 85% of the shorter side on phones and desktops alike.
    const fit = () => {
      const side = Math.min(box.current?.clientWidth ?? 360, box.current?.clientHeight ?? 360);
      map.setMinZoom(Math.max(0.4, Math.log2((0.85 * side) / 130) - 0.4));
      if (!ready.current) map.setZoom(Math.log2((0.85 * side) / 130));
    };
    fit();
    map.on("load", () => {
      ready.current = true;
      pending.current?.();
      pending.current = null;
    });
    map.on("click", "story-halo", (e) => {
      const code = e.features?.[0]?.properties?.code;
      if (typeof code === "string") select.current(code);
    });
    map.on("click", "planes", (e) => {
      const label = e.features?.[0]?.properties?.label;
      if (typeof label === "string") new maplibregl.Popup({ closeButton: false }).setLngLat(e.lngLat).setText(label).addTo(map);
    });
    for (const layer of ["story-halo", "planes"]) {
      map.on("mouseenter", layer, () => (map.getCanvas().style.cursor = "pointer"));
      map.on("mouseleave", layer, () => (map.getCanvas().style.cursor = ""));
    }
    const observer = new ResizeObserver(() => { map.resize(); fit(); });
    observer.observe(box.current);
    return () => {
      observer.disconnect();
      ready.current = false;
      mapRef.current = null;
      map.remove();
    };
  }, []);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const sync = () => {
      const points = storyPoints(stories);
      (map.getSource("stories") as maplibregl.GeoJSONSource | undefined)?.setData(points);
      (map.getSource("land") as maplibregl.GeoJSONSource | undefined)?.setData(landWithHeat(points));
      (map.getSource("planes") as maplibregl.GeoJSONSource | undefined)?.setData(planePoints(showPlanes ? planes : []));
      map.setFilter("story-selected", ["==", ["get", "code"], selected ?? ""]);
      const country = selected ? stories.countries[selected] : undefined;
      if (country) map.easeTo({ center: [country.lon, country.lat], zoom: Math.max(map.getZoom(), 2.4), duration: 900 });
    };
    if (ready.current) sync();
    else pending.current = sync;
  }, [stories, planes, showPlanes, selected]);

  return (
    <div className="globe">
      <div ref={box} className="globe-canvas" />
      {failed && <p className="globe-failed">{failedText}</p>}
    </div>
  );
}
