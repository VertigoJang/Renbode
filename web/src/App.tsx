// SPDX-License-Identifier: AGPL-3.0-only
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type CSSProperties } from "react";
import GlobeMap, { type Padding } from "./components/GlobeMap";
import Info from "./components/Info";
import { ago, BriefingPanel, Conflicts, headline, MarketsPanel, Reports, Signs, when, type PickSound } from "./components/Panels";
import { loadAll, dataUrl } from "./data";
import { LANGS, LANG_INFO, initialLang, t, type Lang } from "./i18n";
import { BrandMark, IconBell, IconVoice, IconVoiceOff, IconX } from "./icons";
import type { Alert, AppData, ServerVoice } from "./types";
import { announce, engineMissing, hasVoice, onSoundLog, onVoiceState, playNow, setVoice, soundLog, voiceState, voiceSupported, type Line, type Outcome, type SoundEvent, type VoiceState } from "./voice";

type Tab = "briefing" | "reports" | "conflicts" | "signs" | "markets";
const TABS: Tab[] = ["briefing", "reports", "conflicts", "signs", "markets"];
const REFRESH_MS = 30_000;
const STALE_MS = 15 * 60_000; // news should refresh every 3 minutes; 15 means something is wrong
const ALERT_MAX_AGE_MS = 6 * 3600_000;
const WAIT_FOR_TRANSLATION_MS = 4 * 60_000;

/** Android Chrome refuses `new Notification()`; the service worker route works everywhere. */
async function showAlert(body: string, tag: string): Promise<void> {
  try {
    if (typeof Notification === "undefined" || Notification.permission !== "granted") return;
    const registration = "serviceWorker" in navigator ? await navigator.serviceWorker.getRegistration() : undefined;
    if (registration) await registration.showNotification("Renbode", { body, tag });
    else new Notification("Renbode", { body, tag });
  } catch {
    /* notifications are optional; never let them break a refresh */
  }
}

function load(key: string): string | null {
  try {
    return localStorage.getItem(key);
  } catch {
    return null;
  }
}
function save(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* storage is a convenience only */
  }
}
// Alerts already announced. Kept in the page as well: where the browser stores nothing (some
// private windows), the same alert would otherwise be announced again at every refresh.
const heardHere = new Set<string>();
function heardIds(): Set<string> {
  let stored: unknown = [];
  try {
    stored = JSON.parse(load("renbode.heard") ?? "[]");
  } catch {
    /* an unreadable list counts as empty */
  }
  return new Set([...(Array.isArray(stored) ? stored.filter((id): id is string => typeof id === "string") : []), ...heardHere]);
}

function alertLines(alert: Alert, lang: Lang): Line[] {
  const shown = headline(alert, lang);
  const tail = (alert.outlets ?? 0) >= 2 ? ` ${t(lang, "reportedBy").replace("{n}", String(alert.outlets))}` : "";
  const here = LANG_INFO[lang].bcp47;
  // Never "breaking" for a notice or for what no newsroom reports yet.
  const label = t(lang, alert.kind ? "noticeWord" : alert.unverified ? "tagUnverified" : "breaking");
  const own = (alert.lang ?? "en") as Lang;
  if (shown.translated || lang === own) return [{ text: `${label}. ${shown.text}.${tail}`, bcp47: here }];
  // No translation yet: say the label in the app language, then the headline in its own.
  return [{ text: `${label}.`, bcp47: here }, { text: alert.title, bcp47: LANG_INFO[own]?.bcp47 ?? "en-US" }];
}

/** How long a new alert may wait for the server's sound file before the device's voice reads it. */
const WAIT_FOR_VOICE_MS = 150_000;

/** The server's sound file for this alert in this language: the chosen voice when it has one,
 *  else another server voice. `expected` is true while a file may still be on its way. */
function serverSound(alert: Alert, lang: Lang, kind: string, voices: ServerVoice[]): { url?: string; expected: boolean } {
  if (kind === "device") return { expected: false };
  const offered = voices.filter((v) => v.languages.includes(lang)).map((v) => v.id);
  if (offered.length === 0) return { expected: false };
  const wanted = offered.includes(kind) ? kind : offered[0];
  for (const id of [wanted, ...offered.filter((other) => other !== wanted)]) {
    const path = alert.audio?.[id]?.[lang];
    if (path) return { url: dataUrl(path), expected: true };
  }
  return { expected: true };
}

function Clock({ lang }: { lang: Lang }) {
  const [now, setNow] = useState(() => new Date());
  useEffect(() => {
    const timer = window.setInterval(() => setNow(new Date()), 1000);
    return () => window.clearInterval(timer);
  }, []);
  const text = new Intl.DateTimeFormat(LANG_INFO[lang].bcp47, { hour: "2-digit", minute: "2-digit", second: "2-digit", hourCycle: "h23", timeZone: "UTC" }).format(now);
  return <time className="clock" dateTime={now.toISOString()}>{text} <abbr title="Coordinated Universal Time">UTC</abbr></time>;
}

export default function App() {
  const [data, setData] = useState<AppData | null>(null);
  const [error, setError] = useState(false);
  const [lang, setLang] = useState<Lang>(initialLang);
  const [tab, setTab] = useState<Tab>("briefing");
  const [country, setCountry] = useState<string | null>(null);
  const [focus, setFocus] = useState<{ code: string; at: number } | null>(null);
  // The side panel starts closed: 0 closed, 1 open, 2 tall (the tall state only differs on phones).
  // On a computer screen the panel is part of the layout and starts open; on a phone it is a sheet that starts closed.
  const [sheet, setSheet] = useState<0 | 1 | 2>(() => (typeof window !== "undefined" && window.matchMedia("(min-width: 1024px)").matches ? 1 : 0));
  const [query, setQuery] = useState("");
  const searchRef = useRef<HTMLInputElement>(null);
  const [statsSlot, setStatsSlot] = useState<HTMLElement | null>(null);
  const [toolsSlot, setToolsSlot] = useState<HTMLElement | null>(null);
  const [dockHeight, setDockHeight] = useState(64);
  const [padding, setPadding] = useState<Padding>({ top: 60, right: 0, bottom: 0, left: 0 });
  const [notify, setNotify] = useState<"off" | "on" | "denied">(
    typeof Notification !== "undefined" && Notification.permission === "granted" ? "on" : "off",
  );
  const [voiceOn, setVoiceOn] = useState(() => load("renbode.voice") === "1");
  const [voiceBrief, setVoiceBrief] = useState(() => load("renbode.voiceBrief") !== "0");
  const [keepAwake, setKeepAwake] = useState(() => load("renbode.awake") === "1");
  const [voiceKind, setVoiceKind] = useState(() => load("renbode.voiceKind") ?? "auto");
  const [testNote, setTestNote] = useState<Outcome | null>(null);
  const [sounds, setSounds] = useState<SoundEvent[]>([]);
  const [voiceMenu, setVoiceMenu] = useState(false);
  const [vState, setVState] = useState<VoiceState>(voiceState());
  const [tick, setTick] = useState(0);

  const langRef = useRef(lang);
  langRef.current = lang;
  const welcomed = useRef(false);
  const voiceRef = useRef({ on: voiceOn, brief: voiceBrief, kind: voiceKind });
  voiceRef.current = { on: voiceOn, brief: voiceBrief, kind: voiceKind };
  const firstLoad = useRef(true);
  const pending = useRef(new Map<string, number>()); // alerts waiting for their translation
  const lastBrief = useRef<string | null>(null);
  const panelRef = useRef<HTMLDivElement>(null);
  const headRef = useRef<HTMLDivElement>(null);
  const dockRef = useRef<HTMLElement>(null);
  const statusRef = useRef<HTMLDivElement>(null);
  const voiceWrap = useRef<HTMLDivElement>(null);
  const drag = useRef<{ y: number; moved: boolean } | null>(null);

  const handleAlerts = useCallback((next: AppData) => {
    const heard = heardIds();
    const now = Date.now();
    const language = langRef.current;
    const fresh = next.alerts.filter((a) => !heard.has(a.story_id) && now - Date.parse(a.time) < ALERT_MAX_AGE_MS);
    // Oldest first so they are spoken in the order they happened; after an absence, the latest two.
    const queue = fresh.sort((a, b) => Date.parse(a.time) - Date.parse(b.time)).slice(firstLoad.current ? -2 : -4);
    let turned = false;
    for (const alert of queue) {
      const shown = headline(alert, language);
      if (voiceRef.current.on && language !== "en" && !shown.translated) {
        // The translation usually arrives with the alert; give it a few minutes before reading the original.
        const since = pending.current.get(alert.story_id) ?? now;
        pending.current.set(alert.story_id, since);
        if (now - since < WAIT_FOR_TRANSLATION_MS) continue;
      }
      const sound = serverSound(alert, language, voiceRef.current.kind, next.voices);
      if (voiceRef.current.on && sound.expected && !sound.url) {
        // The server is still making this alert's sound file; it usually follows within a minute or two.
        const since = pending.current.get(alert.story_id) ?? now;
        pending.current.set(alert.story_id, since);
        if (now - since < WAIT_FOR_VOICE_MS) continue;
      }
      pending.current.delete(alert.story_id);
      heard.add(alert.story_id);
      if (voiceRef.current.on) announce(alertLines(alert, language), sound.url);
      if (!firstLoad.current) void showAlert(shown.text, alert.story_id);
      const code = alert.countries?.find((c) => next.stories.countries[c]);
      if (code && !turned && (voiceRef.current.on || !firstLoad.current)) {
        setFocus({ code, at: now });
        turned = true;
      }
    }
    for (const alert of fresh) if (!queue.includes(alert)) heard.add(alert.story_id);
    const kept = [...heard].slice(-300);
    heardHere.clear();
    kept.forEach((id) => heardHere.add(id));
    save("renbode.heard", JSON.stringify(kept));

    const brief = next.briefing;
    if (brief && lastBrief.current && brief.id !== lastBrief.current && voiceRef.current.on && voiceRef.current.brief) {
      const doc = brief.texts[language] ?? brief.texts.en;
      const spokenLang = brief.texts[language] ? language : "en";
      if (doc) {
        announce([
          { text: t(language, "voiceNewBriefing"), bcp47: LANG_INFO[language].bcp47 },
          { text: doc.headline, bcp47: LANG_INFO[spokenLang].bcp47 },
        ]);
      }
    }
    if (brief) lastBrief.current = brief.id;
    firstLoad.current = false;
  }, []);

  const refresh = useCallback(async () => {
    try {
      const next = await loadAll();
      setData(next);
      setError(false);
      handleAlerts(next);
    } catch {
      setError(true);
    }
  }, [handleAlerts]);

  useEffect(() => {
    void refresh();
    // Re-read every 30 s while the app is on screen. With spoken alerts on it keeps listening in a
    // background tab too, because that is the point of them.
    const timer = window.setInterval(() => {
      setTick((n) => n + 1);
      if (document.visibilityState === "visible" || voiceRef.current.on) void refresh();
    }, REFRESH_MS);
    const onShow = () => {
      if (document.visibilityState === "visible") void refresh();
    };
    document.addEventListener("visibilitychange", onShow);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", onShow);
    };
  }, [refresh]);

  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (event.ctrlKey || event.metaKey || event.altKey || (target && /^(INPUT|SELECT|TEXTAREA)$/.test(target.tagName))) return;
      const index = ["1", "2", "3", "4", "5"].indexOf(event.key);
      if (index >= 0 && TABS[index]) {
        setTab(TABS[index]);
        setSheet((s) => (s === 0 ? 1 : s));
      } else if (event.key === "/" && searchRef.current && searchRef.current.offsetParent !== null) {
        event.preventDefault();
        searchRef.current.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  useEffect(() => {
    document.documentElement.lang = LANG_INFO[lang].bcp47;
    document.documentElement.dir = LANG_INFO[lang].rtl ? "rtl" : "ltr";
    save("renbode.lang", lang);
  }, [lang]);

  // Spoken alerts: restore the saved choice. After a reload the browser wants one tap first.
  useEffect(() => onVoiceState(setVState), []);
  useEffect(() => onSoundLog(() => setSounds(soundLog())), []);
  useEffect(() => {
    if (voiceOn) setVoice(true, false);
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  // Keep the screen on while listening, when asked to.
  useEffect(() => {
    if (!voiceOn || !keepAwake || !("wakeLock" in navigator)) return;
    let lock: WakeLockSentinel | null = null;
    let gone = false;
    const hold = async () => {
      try {
        if (document.visibilityState === "visible") lock = await navigator.wakeLock.request("screen");
        if (gone) void lock?.release();
      } catch {
        /* the system may refuse (low battery); nothing else depends on it */
      }
    };
    void hold();
    document.addEventListener("visibilitychange", hold);
    return () => {
      gone = true;
      document.removeEventListener("visibilitychange", hold);
      void lock?.release();
    };
  }, [voiceOn, keepAwake]);

  // The globe keeps clear of what floats over it: measure the top bar, the dock and the open panel.
  useLayoutEffect(() => {
    const panel = panelRef.current;
    const head = headRef.current;
    const dock = dockRef.current;
    if (!panel || !head || !dock) return;
    let timer = 0;
    const measure = () => {
      const p = panel.getBoundingClientRect();
      const d = dock.getBoundingClientRect();
      const top = Math.round(head.getBoundingClientRect().bottom) + 8;
      const wide = window.matchMedia("(min-width: 900px)").matches;
      const rtl = document.documentElement.dir === "rtl";
      const open = sheet !== 0;
      const side = wide && open ? Math.round(rtl ? p.right : window.innerWidth - p.left) : 0;
      const fromBottom = window.innerHeight - Math.min(d.top, !wide && open ? p.top : d.top);
      setDockHeight(Math.round(d.height));
      if (window.matchMedia("(min-width: 1024px)").matches) {
        // Computer layout: the menu stands at one side, the panel at the other, a status line below.
        const status = statusRef.current?.getBoundingClientRect().height ?? 0;
        const menu = Math.round(d.width);
        setPadding({ top, bottom: Math.round(status) + 8, left: rtl ? side : menu, right: rtl ? menu : side });
        return;
      }
      setPadding({
        top,
        bottom: Math.round(Math.min(fromBottom + 8, window.innerHeight * 0.66)),
        left: rtl ? side : 0,
        right: rtl ? 0 : side,
      });
    };
    const later = () => {
      window.clearTimeout(timer);
      timer = window.setTimeout(measure, 320); // after the panel has finished sliding
    };
    measure();
    later();
    const observer = new ResizeObserver(later);
    observer.observe(panel);
    observer.observe(head);
    observer.observe(dock);
    window.addEventListener("resize", later);
    return () => {
      window.clearTimeout(timer);
      observer.disconnect();
      window.removeEventListener("resize", later);
    };
  }, [lang, sheet]);

  useEffect(() => {
    if (!voiceMenu) return;
    const away = (event: PointerEvent) => {
      if (!voiceWrap.current?.contains(event.target as Node)) setVoiceMenu(false);
    };
    document.addEventListener("pointerdown", away);
    return () => document.removeEventListener("pointerdown", away);
  }, [voiceMenu]);

  const openStory = (id: string) => {
    setCountry(null);
    setTab("reports");
    setSheet((s) => (s === 0 ? 1 : s));
    window.setTimeout(() => document.getElementById(`story-${id}`)?.scrollIntoView({ behavior: "smooth", block: "start" }), 80);
  };
  const pickCountry = (code: string | null) => {
    setCountry(code);
    if (code) {
      setTab("reports");
      setSheet((s) => (s === 0 ? 1 : s));
    }
  };
  const askNotify = async () => {
    if (typeof Notification === "undefined") return setNotify("denied");
    const answer = await Notification.requestPermission();
    setNotify(answer === "granted" ? "on" : "denied");
  };
  /** The greeting in the chosen voice: the server's recording when it has one, else the device's voice. */
  const welcomeSound = (kind: string): string | undefined => {
    if (kind === "device" || serverVoices.length === 0) return undefined;
    const wanted = serverVoices.find((v) => v.id === kind) ?? serverVoices[0];
    const path = wanted.welcome?.[lang] ?? serverVoices.map((v) => v.welcome?.[lang]).find(Boolean);
    return path ? dataUrl(path) : undefined;
  };
  /** Said once after the page is opened, as soon as sound is on and the data is here. */
  const sayWelcome = () => {
    if (welcomed.current) return false;
    const sound = welcomeSound(voiceKind);
    // A server voice is chosen but the server has not made its greeting yet: say nothing in another voice.
    if (!sound && voiceKind !== "device" && serverVoices.length > 0) return false;
    welcomed.current = true;
    announce([{ text: t(lang, "welcome"), bcp47: LANG_INFO[lang].bcp47 }], sound);
    return true;
  };
  const switchVoice = (on: boolean) => {
    setVoiceOn(on);
    save("renbode.voice", on ? "1" : "0");
    setVoice(on, true);
    if (!on) return;
    // Heard at once in the voice that will read the alerts, when the server has one: the greeting
    // the first time, afterwards a short confirmation.
    const trial = trialSound(voiceKind);
    if (!sayWelcome()) announce([{ text: t(lang, "voiceReady"), bcp47: LANG_INFO[lang].bcp47 }], trial);
    const latest = data?.alerts[0];
    if (latest && Date.now() - Date.parse(latest.time) < ALERT_MAX_AGE_MS) {
      const sound = serverSound(latest, lang, voiceKind, data?.voices ?? []).url;
      if (!sound || sound !== trial) announce(alertLines(latest, lang), sound);  // not twice when the alert itself served as the trial
    }
  };
  const serverVoices = (data?.voices ?? []).filter((v) => v.languages.includes(lang));
  /** A sound file for trying a voice: the chosen voice's fixed sentence, else the newest alert the
   *  server has spoken, else another server voice's sentence. Nothing when the device's voice is chosen. */
  const trialSound = (kind: string): string | undefined => {
    if (kind === "device" || serverVoices.length === 0) return undefined;
    const wanted = serverVoices.find((v) => v.id === kind) ?? serverVoices[0];
    const own = wanted.test?.[lang];
    if (own) return dataUrl(own);
    const spoken = (data?.alerts ?? []).map((a) => serverSound(a, lang, kind, data?.voices ?? []).url).find(Boolean);
    if (spoken) return spoken;
    const other = serverVoices.map((v) => v.test?.[lang]).find(Boolean);
    return other ? dataUrl(other) : undefined;
  };
  /** The server's reading of a text in a language: in the chosen voice when it has one, else in another server voice. */
  const pickSound: PickSound = (sounds, language) => {
    if (!sounds || voiceKind === "device") return undefined;
    const have = Object.keys(sounds).filter((id) => sounds[id]?.[language]);
    const order = (data?.voices ?? []).map((v) => v.id).filter((id) => have.includes(id));
    const wanted = have.includes(voiceKind) ? voiceKind : order[0] ?? have[0];
    return wanted ? dataUrl(sounds[wanted][language]) : undefined;
  };
  const chooseVoice = (kind: string) => {
    setVoiceKind(kind);
    save("renbode.voiceKind", kind);
    setTestNote(null);
  };
  /** A test in the chosen voice. Says afterwards what was played, so silence can be told from a fault. */
  const testVoice = () => {
    setTestNote(null);
    playNow([{ text: `${t(lang, "breaking")}. ${t(lang, "voiceSample")}`, bcp47: LANG_INFO[lang].bcp47 }], trialSound(voiceKind), setTestNote);
  };
  const usesDevice = voiceKind === "device" || serverVoices.length === 0;
  const voiceName = (id: string) =>
    id === "f1" ? t(lang, "voiceFemale") : id === "m1" ? t(lang, "voiceMale") : id === "gemini" ? t(lang, "voiceGemini") : id;

  const alerts = data?.alerts ?? [];
  const top = alerts.length > 0 ? alerts[tick % alerts.length] : undefined;
  const topShown = top ? headline(top, lang) : null;
  // The map colours a country by the strongest listed conflict that takes place there.
  const levels = useMemo(() => {
    const out: Record<string, number> = {};
    for (const c of data?.conflicts ?? []) {
      const level = c.intensity?.level ?? 0;
      if (level > 0) for (const code of c.areas ?? c.countries) out[code] = Math.max(out[code] ?? 0, level);
    }
    return out;
  }, [data?.conflicts]);
  // A visitor who left sound on is greeted when the first data arrives. (A browser that allows no
  // sound before a click keeps it until then, like any other spoken line.)
  const hasData = Boolean(data);
  useEffect(() => {
    if (hasData && voiceOn) sayWelcome();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [hasData, voiceOn]);
  // Changing the screen says in one sentence what is on it (with sound on; in the device's own
  // voice, because these numbers change too often for the server to record them).
  const firstTab = useRef(true);
  useEffect(() => {
    if (firstTab.current) { firstTab.current = false; return; }
    if (!voiceOn || !data) return;
    let text = t(lang, tab);
    if (tab === "reports") {
      text = t(lang, "sumReports").replace("{n}", String(data.stories.stories.length)).replace("{u}", String(data.stories.stories.filter((s) => s.priority === "high").length));
    } else if (tab === "conflicts") {
      const top = [...data.conflicts].sort((a, b) => (b.intensity?.score ?? 0) - (a.intensity?.score ?? 0))[0];
      text = t(lang, "sumConflicts").replace("{n}", String(data.conflicts.length));
      if (top?.intensity && top.intensity.level > 0) {
        text += " " + t(lang, "sumConflictsTop").replace("{name}", top.names[lang] ?? top.names.en ?? "").replace("{word}", t(lang, `lvl${top.intensity.level}` as "lvl1"));
      }
    } else if (tab === "signs" && data.advisories) {
      text = t(lang, "sumSigns").replace("{n}", String(data.advisories.countries.length)).replace("{e}", String(data.advisories.events.length));
    } else if (tab === "markets" && data.markets) {
      const all = data.markets.groups.flatMap((g) => g.items);
      const said = ["SP500", "RBRTE", "VIXCLS"].map((id) => all.find((item) => item.id === id)).filter((item) => item && item.change != null);
      if (said.length) text = `${t(lang, "markets")}. ` + said.map((item) => `${item!.name} ${item!.change! > 0 ? "+" : ""}${item!.change!.toFixed(1)}%`).join(". ") + ".";
    }
    announce([{ text, bcp47: LANG_INFO[lang].bcp47 }]);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tab]);
  const isStale = data && !data.meta.sample && Date.now() - Date.parse(data.stories.generated_at) > STALE_MS;
  const cut = data ? data.stories.sources_reached === 0 && (data.stories.sources_total ?? 0) > 0 : false;
  const brief = data?.briefing;
  const briefTranslated = Boolean(brief?.texts[lang]);
  const voiceLabel = t(lang, "voice");

  const credits = data && (
    <ul className="credits">
      {data.meta.attribution.map((line) => <li key={line}>{line}</li>)}
    </ul>
  );
  const panelInfo = data && (
    <Info label={t(lang, "about")} closeLabel={t(lang, "close")}>
      {tab === "briefing" && (
        <>
          <p>{brief?.ai_generated ? t(lang, "aiWritten") : t(lang, "notAi")}</p>
          {brief && !briefTranslated && lang !== "en" && <p>{t(lang, "noTranslation")}</p>}
          {brief && <p>{brief.audio[briefTranslated ? lang : "en"] ? t(lang, "serverVoice") : t(lang, "deviceVoice")}: {LANG_INFO[briefTranslated ? lang : "en"].name}</p>}
          {brief && <p className="stamp">{t(lang, "updated")}: {when(brief.generated_at, lang)}</p>}
        </>
      )}
      {tab === "reports" && (
        <>
          <p>{t(lang, "notProof")}</p>
          {lang !== "en" && <p>{t(lang, "aiTranslated")}</p>}
          <p className="stamp">{t(lang, "updated")}: {when(data.stories.generated_at, lang)}</p>
        </>
      )}
      {tab === "markets" && (
        <>
          <p>{t(lang, "marketsInfo")}</p>
          {data.markets && (
            <p className="sources">
              {Object.entries(data.markets.sources).map(([id, source]) => (
                <a key={id} href={source.url} target="_blank" rel="noopener noreferrer">{source.name}{source.error ? " –" : ""}</a>
              ))}
            </p>
          )}
          {/* A notice a source requires is shown in its own words. */}
          {data.markets && Object.values(data.markets.sources).filter((source) => source.notice).map((source) => <p key={source.name} className="stamp" lang="en" dir="ltr">{source.notice}</p>)}
          {data.markets && <p className="stamp">{t(lang, "updated")}: {when(data.markets.generated_at, lang)}</p>}
        </>
      )}
      {tab === "signs" && (
        <>
          <p>{t(lang, "signsInfo")}</p>
          <p>{t(lang, "signsNotForecast")}</p>
          {data.advisories && (
            <p className="sources">
              {Object.entries(data.advisories.governments).map(([id, gov]) => (
                <a key={id} href={gov.home} target="_blank" rel="noopener noreferrer">{gov.names[lang] ?? gov.names.en}{gov.error ? " –" : ""} <span className="num">{gov.countries}</span></a>
              ))}
            </p>
          )}
          {data.advisories && <p className="stamp">{t(lang, "updated")}: {when(data.advisories.generated_at, lang)}</p>}
        </>
      )}
      {tab === "conflicts" && (
        <>
          <p>{t(lang, "intensityInfo")}</p>
          <p>{t(lang, "autoAdded")}</p>
          <p>{t(lang, "unverified")}</p>
        </>
      )}
      {credits}
    </Info>
  );
  const mapInfo = data && (
    <Info label={t(lang, "about")} closeLabel={t(lang, "close")} side="up">
      <p>{t(lang, "aircraftNote")}</p>
      <p>{t(lang, "estimated")}</p>
      <p>{t(lang, "nightNote")}</p>
      <p>{t(lang, "imagery")}</p>
      {data.aircraft && <p className="stamp">{data.aircraft.attribution}, {t(lang, "updated")}: {when(data.aircraft.generated_at, lang)}</p>}
    </Info>
  );

  const voiceTitle = notify === "on" ? t(lang, "alertsOn") : notify === "denied" ? t(lang, "alertsDenied") : t(lang, "alertsOff");
  return (
    <div className={`app sheet-${sheet}`} style={{ "--dock-h": `${dockHeight}px`, "--panel-top": `${padding.top}px` } as CSSProperties}>
      <main className="stage">
        {data ? (
          <GlobeMap
            stories={data.stories} levels={levels} aircraft={data.aircraft} lang={lang} selected={country} focus={focus}
            onSelect={pickCountry} padding={padding} info={mapInfo} sample={data.meta.sample}
            slots={{ stats: statsSlot, tools: toolsSlot }}
          />
        ) : (
          <div className="globe"><div className="stars" aria-hidden="true" /><p className="globe-failed">{error ? t(lang, "loadFailed") : t(lang, "loading")}</p></div>
        )}
      </main>

      {/* Top: a slim bar with the state and the key numbers only. */}
      <div className="head" ref={headRef}>
        <header className="telemetry glass">
          <h1><BrandMark />Renbode</h1>
          <span className="maker">made by VertigoJang</span>
          <span className={`badge${isStale || cut ? " badge-off" : ""}`} title={data ? when(data.stories.generated_at, lang) : ""}>
            <i aria-hidden="true" />
            {t(lang, "live")}
          </span>
          <Clock lang={lang} />
          <input
            ref={searchRef} className="search" type="search" value={query} aria-label={t(lang, "search")} placeholder={`${t(lang, "search")}  ( / )`}
            onChange={(e) => { setQuery(e.target.value); if (e.target.value) { setTab("reports"); setSheet((s) => (s === 0 ? 1 : s)); } }}
          />
          <span className="spacer" />
          <div className="tele-stats" ref={setStatsSlot} />
        </header>
        {data?.meta.sample && <p className="notice glass">{t(lang, "sample")}</p>}
        {isStale && !cut && <p className="notice notice-bad glass">{t(lang, "stale")} {when(data.stories.generated_at, lang)}</p>}
        {cut && <p className="notice notice-bad glass">{t(lang, "newsInterrupted")}</p>}
        {top && topShown && (
          <button type="button" className="ticker glass" onClick={() => {
            // A notice opens the screen it is about; a report opens the report.
            if (top.kind) setTab(top.kind === "market" ? "markets" : top.kind === "sign" ? "signs" : "conflicts");
            else openStory(top.story_id);
            const code = top.countries?.[0];
            if (code) setFocus({ code, at: Date.now() });
          }}>
            <b className={top.unverified || top.kind ? "ticker-unverified" : undefined}>{t(lang, top.kind ? "noticeWord" : top.unverified ? "tagUnverified" : "breaking")}</b>
            <span key={top.story_id} className="ticker-text" dir="auto" lang={topShown.translated ? LANG_INFO[lang].bcp47 : "en"}>{topShown.text}</span>
            <time dateTime={top.time}>{ago(top.time, lang)}</time>
            {alerts.length > 1 && <span className="ticker-count">{(tick % alerts.length) + 1}/{alerts.length}</span>}
          </button>
        )}
      </div>

      {/* Side: the list and detail panel. Closed at first; a tab, a marker or the breaking line opens it.
          On a phone it is a sheet that rises from the bottom. */}
      <aside className="panel glass" ref={panelRef} aria-hidden={sheet === 0}>
        <button
          type="button" className="grip" aria-label={t(lang, "resize")}
          onPointerDown={(e) => {
            drag.current = { y: e.clientY, moved: false };
            e.currentTarget.setPointerCapture(e.pointerId); // the finger may leave the handle while dragging
          }}
          onPointerUp={(e) => {
            const from = drag.current;
            drag.current = null;
            const dy = from ? e.clientY - from.y : 0;
            if (dy < -24) setSheet((s) => (s < 2 ? ((s + 1) as 0 | 1 | 2) : s));
            else if (dy > 24) setSheet((s) => (s > 0 ? ((s - 1) as 0 | 1 | 2) : s));
            else setSheet((s) => (s === 2 ? 1 : 2));
          }}
        >
          <i aria-hidden="true" />
        </button>
        <div className="panel-head">
          <h2>
            {t(lang, tab)}
            {tab === "reports" && data && <span className="tab-count">{data.stories.stories.length}</span>}
          </h2>
          {panelInfo}
          <button type="button" className="icon-btn panel-close" aria-label={t(lang, "close")} title={t(lang, "close")} onClick={() => setSheet(0)}><IconX /></button>
        </div>
        <div className="panel-body" role="tabpanel">
          {!data && <p className="empty">{error ? t(lang, "loadFailed") : t(lang, "loading")}</p>}
          {data && tab === "briefing" && <BriefingPanel data={data} lang={lang} onOpenStory={openStory} pick={pickSound} />}
          {data && tab === "reports" && <Reports data={data} lang={lang} country={country} query={query} onClear={() => { setCountry(null); setQuery(""); }} onCountry={pickCountry} pick={pickSound} />}
          {data && tab === "signs" && <Signs data={data} lang={lang} />}
          {data && tab === "markets" && <MarketsPanel data={data} lang={lang} />}
          {data && tab === "conflicts" && (
            <Conflicts data={data} lang={lang} onOpenStory={openStory} onPick={(c) => setCountry(c.countries.find((code) => data.stories.countries[code]) ?? null)} />
          )}
        </div>
      </aside>

      {/* Bottom: the dock with the views, the map layers and the main actions. */}
      <footer className="dock glass" ref={dockRef}>
        <nav className="tabs" role="tablist">
          {TABS.map((name) => (
            <button
              key={name} type="button" role="tab" aria-selected={sheet !== 0 && tab === name}
              onClick={() => {
                // The tab of the open view closes the panel; any other tab opens that view.
                if (sheet !== 0 && tab === name) setSheet(0);
                else { setTab(name); setSheet((s) => (s === 0 ? 1 : s)); }
              }}
            >
              {t(lang, name)}
              {name === "reports" && data && <span className="tab-count">{data.stories.stories.length}</span>}
              <kbd className="tab-key" aria-hidden="true">{TABS.indexOf(name) + 1}</kbd>
            </button>
          ))}
        </nav>
        <div className="dock-group dock-map" ref={setToolsSlot} />
        <div className="dock-group">
          <div className="voice" ref={voiceWrap}>
            <button
              type="button" className={`icon-btn voice-btn voice-${voiceOn ? vState : "off"}`} aria-pressed={voiceOn}
              aria-expanded={voiceMenu} aria-label={voiceLabel} title={voiceLabel} onClick={() => setVoiceMenu((open) => !open)}
            >
              {voiceOn ? <IconVoice /> : <IconVoiceOff />}
            </button>
            {voiceMenu && (
              <div className="voice-pop" role="dialog" aria-label={t(lang, "voice")}>
                <button type="button" className="icon-btn info-close" aria-label={t(lang, "close")} onClick={() => setVoiceMenu(false)}><IconX /></button>
                <label className="switch switch-main">
                  <input type="checkbox" checked={voiceOn} disabled={!voiceSupported() && (data?.voices ?? []).length === 0} onChange={(e) => switchVoice(e.target.checked)} />
                  <span>{t(lang, "voice")}</span>
                </label>
                <p>{t(lang, "voiceIntro")}</p>
                {serverVoices.length > 0 && (
                  <label className="voice-kind">
                    <span>{t(lang, "voiceChoice")}</span>
                    <select value={serverVoices.some((v) => v.id === voiceKind) || voiceKind === "device" ? voiceKind : "auto"} onChange={(e) => chooseVoice(e.target.value)}>
                      <option value="auto">{t(lang, "voiceAuto")}</option>
                      {serverVoices.map((v) => <option key={v.id} value={v.id}>{voiceName(v.id)}</option>)}
                      <option value="device">{t(lang, "voiceDevice")}</option>
                    </select>
                  </label>
                )}
                {serverVoices.length > 0 && !usesDevice && <p className="voice-note">{t(lang, "voiceMadeNote")}</p>}
                {!usesDevice ? null
                  : !voiceSupported() || (voiceOn && engineMissing()) ? <p className="warn">{t(lang, "noEngine")}</p>
                  : voiceOn && (vState === "no-voice" || !hasVoice(LANG_INFO[lang].bcp47)) ? <p className="warn">{t(lang, "noVoice")}</p> : null}
                {voiceOn && vState === "needs-tap" && <p className="warn">{t(lang, "voiceTap")}</p>}
                <label className="switch">
                  <input type="checkbox" checked={voiceBrief} disabled={!voiceOn} onChange={(e) => { setVoiceBrief(e.target.checked); save("renbode.voiceBrief", e.target.checked ? "1" : "0"); }} />
                  <span>{t(lang, "voiceBrief")}</span>
                </label>
                {"wakeLock" in navigator && (
                  <label className="switch">
                    <input type="checkbox" checked={keepAwake} disabled={!voiceOn} onChange={(e) => { setKeepAwake(e.target.checked); save("renbode.awake", e.target.checked ? "1" : "0"); }} />
                    <span>{t(lang, "keepAwake")}</span>
                  </label>
                )}
                <button
                  type="button" className="pill"
                  onClick={testVoice}
                >
                  {t(lang, "voiceTest")}
                </button>
                {testNote && (
                  <p className={testNote === "file" || testNote === "device" ? "voice-note" : "warn"} role="status">
                    {t(lang, testNote === "file" ? "testPlayed" : testNote === "device" ? "testDevice" : testNote === "failed" ? "testFailed" : "testSilent")}
                  </p>
                )}
                <details className="voice-log">
                  <summary>{t(lang, "soundLog")} · {__BUILD__}</summary>
                  {sounds.length === 0 ? <p>–</p> : (
                    <ol>
                      {sounds.map((event, index) => (
                        <li key={`${event.at}-${index}`}>
                          <time>{new Date(event.at).toLocaleTimeString("en-GB", { hour12: false })}</time> {event.kind} · {event.file} · {event.result}
                        </li>
                      ))}
                    </ol>
                  )}
                </details>
              </div>
            )}
          </div>
          <button
            type="button" className={`icon-btn bell bell-${notify}`} onClick={() => void askNotify()} disabled={notify === "on"}
            aria-label={voiceTitle} title={voiceTitle}
          >
            <IconBell />
          </button>
          <label className="lang">
            <span className="sr">{t(lang, "language")}</span>
            <select value={lang} onChange={(e) => setLang(e.target.value as Lang)}>
              {LANGS.map((code) => <option key={code} value={code}>{LANG_INFO[code].name}</option>)}
            </select>
          </label>
        </div>
      </footer>

      {/* Computer layout only: a line at the bottom with the state of the sources. */}
      <div className="statusbar" ref={statusRef}>
        {data && (data.stories.sources_total ?? 0) > 0 && (
          <span>{t(lang, "sources")} <b className="num">{data.stories.sources_reached ?? 0}/{data.stories.sources_total}</b></span>
        )}
        {data && <span>{t(lang, "reports")} <time dateTime={data.stories.generated_at}>{ago(data.stories.generated_at, lang)}</time></span>}
        {data?.briefing && <span>{t(lang, "briefing")} <time dateTime={data.briefing.generated_at}>{ago(data.briefing.generated_at, lang)}</time></span>}
        {data?.advisories && <span>{t(lang, "signs")} <time dateTime={data.advisories.generated_at}>{ago(data.advisories.generated_at, lang)}</time></span>}
        {data?.markets && <span>{t(lang, "markets")} <time dateTime={data.markets.generated_at}>{ago(data.markets.generated_at, lang)}</time></span>}
        <span className="statusbar-credit">{(data?.meta.attribution ?? []).slice(0, 2).join(" | ")}</span>
      </div>
    </div>
  );
}
