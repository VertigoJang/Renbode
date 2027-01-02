// SPDX-License-Identifier: AGPL-3.0-only
export type Level = "high" | "medium" | "low";

export interface Credibility {
  score: number;
  level: Level;
  factors: { independent_sources?: number; best_tier?: number; official_source?: boolean; state_media_only?: boolean };
}
export interface Story {
  id: string;
  title: string;
  /** The headline in the other app languages, translated by AI. Missing until translated. */
  /** Language of `title` when it is not English. */
  lang?: string;
  titles?: Record<string, string>;
  published: string;
  updated: string;
  countries: string[];
  sources: { id: string; name: string; type: string; url: string; social?: string }[];
  /** Only reporters' or analysts' accounts say it so far: no newsroom, no official body. */
  unverified?: boolean;
  report_count?: number;
  reports?: { source: string; title: string; url: string; published: string }[];
  credibility: Credibility;
  priority: Level;
  classified_by?: "ai" | "rule";
}
export interface Country {
  lat: number;
  lon: number;
  n3: string;
  names: Record<string, string>;
}
export interface StoriesFile {
  generated_at: string;
  sources_total?: number;
  sources_reached?: number;
  stories: Story[];
  countries: Record<string, Country>;
}
export interface BriefDoc {
  headline: string;
  sections: { title: string; text: string; story_ids: string[] }[];
}
export interface Briefing {
  id: string;
  generated_at: string;
  ai_generated: boolean;
  texts: Record<string, BriefDoc>;
  audio: Record<string, string>;
}
export interface Conflict {
  id: string;
  names: Record<string, string>;
  countries: string[];
  status: string;
  story_count: number;
  report_count?: number;
  outlet_count?: number;
  /** How intense the reports of the last two days show it to be: level 0 (nothing) to 4, with the parts of the score. */
  intensity?: { level: number; score: number; factors: { reports: number; outlets: number; urgent: number; violent: number } };
  /** The countries to mark on the map: where it happens, not every party. */
  areas?: string[];
  timeline: { story_id: string; time: string; title: string; credibility: number; priority: Level }[];
}
export interface Plane {
  hex: string;
  callsign: string;
  registration: string;
  type: string;
  lat: number;
  lon: number;
  altitude_ft: number | null;
  on_ground: boolean;
  speed_kt: number | null;
  heading: number | null;
  position_age_s: number | null;
  position_time?: string;
  track?: [number, number][];
  category?: string;
  description?: string;
  operator?: string;
  emergency?: string | null;
}
export interface AircraftFile {
  generated_at: string;
  attribution: string;
  aircraft: Plane[];
}
export interface Alert {
  /** Set for a notice (not a news report): a conflict that rose a level, a government's step, a market figure that moved far. */
  kind?: "intensity" | "sign" | "market";
  story_id: string;
  title: string;
  /** Language of `title` when it is not English. */
  lang?: string;
  titles?: Record<string, string>;
  time: string;
  credibility: number;
  countries?: string[];
  outlets?: number;
  unverified?: boolean;
  /** Sound files made on the server: voice id -> language -> path below data/. */
  audio?: Record<string, Record<string, string>>;
}
/** A voice the server can speak alerts with, and the languages it has. */
export interface ServerVoice {
  id: string;
  languages: string[];
  /** A fixed sentence in this voice, for trying it: language -> path below the data folder. */
  test?: Record<string, string>;
  /** The greeting in this voice, per language: a sound file below the data folder. */
  welcome?: Record<string, string>;
}
/** Sound files of one text: voice -> language -> path below the data folder. */
export type Sounds = Record<string, Record<string, string>>;
/** What the server's voices read when a listener asks: the briefing and the reports' headlines. */
export interface Listen {
  briefing: { id: string; audio: Sounds } | null;
  stories: Record<string, Sounds>;
}
export interface Meta {
  sample: boolean;
  attribution: string[];
}
export interface AppData {
  meta: Meta;
  stories: StoriesFile;
  briefing: Briefing | null;
  conflicts: Conflict[];
  aircraft: AircraftFile | null;
  alerts: Alert[];
  voices: ServerVoice[];
  listen: Listen;
  advisories: Advisories | null;
  markets: Markets | null;
}

/** What one government says about one country, on the common scale 0-3. */
export interface AdvisoryLevel {
  level: number;
  partial?: boolean;
  flags: string[];
  updated?: string | null;
  url?: string;
}
export interface Advisories {
  generated_at: string;
  governments: Record<string, { names: Record<string, string>; home: string; countries: number; error?: boolean }>;
  countries: { code: string; names: Record<string, string>; score: number; levels: Record<string, AdvisoryLevel> }[];
  events: { time: string; gov: string; code: string; kind: "raised" | "lowered" | "flag"; from?: number; to?: number; flag?: string; url?: string; names: Record<string, string> }[];
}

/** One daily market figure with the day it is from and the days before it. */
export interface MarketItem {
  id: string;
  name: string;
  unit: string;
  digits: number;
  source: string;
  date: string;
  value: number;
  change: number | null;
  series: number[];
}
export interface Markets {
  generated_at: string;
  groups: { id: string; items: MarketItem[] }[];
  sources: Record<string, { name: string; url: string; notice?: string; error?: boolean }>;
}
