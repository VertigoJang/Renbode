// SPDX-License-Identifier: AGPL-3.0-only
// Reads the JSON files the server pipeline writes into ./data/. No other backend exists.
import type { AppData } from "./types";

const BASE = import.meta.env.BASE_URL + "data/";

async function get<T>(name: string, fallback: T | undefined = undefined): Promise<T> {
  try {
    // Always ask the server, but an unchanged file answers with a tiny "not modified" reply.
    const res = await fetch(BASE + name, { cache: "no-cache" });
    if (!res.ok) throw new Error(`${name}: HTTP ${res.status}`);
    return (await res.json()) as T;
  } catch (err) {
    if (fallback !== undefined) return fallback;
    throw err;
  }
}

export function dataUrl(path: string): string {
  return BASE + path;
}

export async function loadAll(): Promise<AppData> {
  const [meta, stories, briefing, conflicts, aircraft, alerts, listen, advisories, markets] = await Promise.all([
    get<AppData["meta"]>("meta.json"),
    get<AppData["stories"]>("stories.json"),
    get<AppData["briefing"]>("briefing.json", null),
    get<{ conflicts: AppData["conflicts"] }>("conflicts.json", { conflicts: [] }),
    get<AppData["aircraft"]>("aircraft.json", null),
    get<{ alerts: AppData["alerts"]; voices?: AppData["voices"] }>("alerts.json", { alerts: [] }),
    get<Partial<AppData["listen"]>>("listen.json", {}),
    get<AppData["advisories"]>("advisories.json", null),
    get<AppData["markets"]>("markets.json", null),
  ]);
  return {
    meta, stories, briefing, conflicts: conflicts.conflicts, aircraft, alerts: alerts.alerts, voices: alerts.voices ?? [],
    listen: { briefing: listen.briefing ?? null, stories: listen.stories ?? {} },
    advisories: advisories && Array.isArray(advisories.countries) && Array.isArray(advisories.events) ? advisories : null,
    markets: markets && Array.isArray(markets.groups) ? markets : null,
  };
}
