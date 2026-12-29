// SPDX-License-Identifier: AGPL-3.0-only
import { useCallback, useEffect, useRef, useState } from "react";
import GlobeMap from "./components/GlobeMap";
import { Aircraft, BriefingPanel, Conflicts, Reports } from "./components/Panels";
import { loadAll } from "./data";
import { LANGS, LANG_INFO, initialLang, t, type Lang } from "./i18n";
import type { AppData } from "./types";

type Tab = "briefing" | "reports" | "conflicts" | "aircraft";
const TABS: Tab[] = ["briefing", "reports", "conflicts", "aircraft"];
const REFRESH_MS = 30_000;
const STALE_MS = 15 * 60_000; // news should refresh every 3 minutes; 15 means something is wrong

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

function remember(key: string, value: string): void {
  try {
    localStorage.setItem(key, value);
  } catch {
    /* storage is a convenience only */
  }
}

export default function App() {
  const [data, setData] = useState<AppData | null>(null);
  const [error, setError] = useState(false);
  const [lang, setLang] = useState<Lang>(initialLang);
  const [tab, setTab] = useState<Tab>("briefing");
  const [country, setCountry] = useState<string | null>(null);
  const [notify, setNotify] = useState<"off" | "on" | "denied">(
    typeof Notification !== "undefined" && Notification.permission === "granted" ? "on" : "off",
  );
  const seenAlerts = useRef<Set<string> | null>(null);

  const refresh = useCallback(async () => {
    try {
      const next = await loadAll();
      setData(next);
      setError(false);
      const ids = next.alerts.map((a) => a.story_id);
      if (seenAlerts.current) {
        for (const alert of next.alerts) {
          if (!seenAlerts.current.has(alert.story_id)) void showAlert(alert.title, alert.story_id);
        }
      }
      seenAlerts.current = new Set(ids);
    } catch {
      setError(true);
    }
  }, []);

  useEffect(() => {
    void refresh();
    // Re-read every 30 s, but only while the app is on screen: no battery or data use in the background.
    const timer = window.setInterval(() => {
      if (document.visibilityState === "visible") void refresh();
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
    document.documentElement.lang = LANG_INFO[lang].bcp47;
    document.documentElement.dir = LANG_INFO[lang].rtl ? "rtl" : "ltr";
    remember("renbode.lang", lang);
  }, [lang]);

  const openStory = (id: string) => {
    setCountry(null);
    setTab("reports");
    window.setTimeout(() => document.getElementById(`story-${id}`)?.scrollIntoView({ behavior: "smooth", block: "center" }), 60);
  };
  const askNotify = async () => {
    if (typeof Notification === "undefined") return setNotify("denied");
    const answer = await Notification.requestPermission();
    setNotify(answer === "granted" ? "on" : "denied");
  };

  const top = data?.alerts[0];
  return (
    <div className="app">
      <header className="bar">
        <h1>Ren<span>bode</span></h1>
        <button type="button" className={`bell bell-${notify}`} onClick={() => void askNotify()} disabled={notify === "on"}>
          {notify === "on" ? t(lang, "alertsOn") : notify === "denied" ? t(lang, "alertsDenied") : t(lang, "alertsOff")}
        </button>
        <label className="lang">
          <span className="sr">{t(lang, "language")}</span>
          <select value={lang} onChange={(e) => setLang(e.target.value as Lang)}>
            {LANGS.map((code) => <option key={code} value={code}>{LANG_INFO[code].name}</option>)}
          </select>
        </label>
      </header>

      {data?.meta.sample && <p className="sample">{t(lang, "sample")}</p>}
      {data && !data.meta.sample && Date.now() - Date.parse(data.stories.generated_at) > STALE_MS && (
        <p className="sample stale">
          {t(lang, "stale")} {new Intl.DateTimeFormat(LANG_INFO[lang].bcp47, { dateStyle: "medium", timeStyle: "short" }).format(new Date(data.stories.generated_at))}
        </p>
      )}
      {top && (
        <button type="button" className="alert" onClick={() => openStory(top.story_id)}>
          <b>{t(lang, "breaking")}</b>
          <span lang="en" dir="auto">{top.title}</span>
        </button>
      )}

      <main className="stage">
        {data ? (
          <GlobeMap
            stories={data.stories}
            planes={data.aircraft?.aircraft ?? []}
            showPlanes={tab === "aircraft"}
            selected={country}
            onSelect={(code) => { setCountry(code); setTab("reports"); }}
            failedText={t(lang, "mapFailed")}
          />
        ) : (
          <div className="globe"><p className="globe-failed">{error ? t(lang, "loadFailed") : t(lang, "loading")}</p></div>
        )}
        <div className="panel">
          <nav className="tabs" role="tablist">
            {TABS.map((name) => (
              <button key={name} type="button" role="tab" aria-selected={tab === name} onClick={() => setTab(name)}>
                {t(lang, name)}
              </button>
            ))}
          </nav>
          <div className="panel-body" role="tabpanel">
            {!data && <p className="empty">{error ? t(lang, "loadFailed") : t(lang, "loading")}</p>}
            {data && tab === "briefing" && <BriefingPanel data={data} lang={lang} onOpenStory={openStory} />}
            {data && tab === "reports" && <Reports data={data} lang={lang} country={country} onClear={() => setCountry(null)} />}
            {data && tab === "conflicts" && (
              <Conflicts data={data} lang={lang} onOpenStory={openStory} onPick={(c) => setCountry(c.countries.find((code) => data.stories.countries[code]) ?? null)} />
            )}
            {data && tab === "aircraft" && <Aircraft data={data} lang={lang} />}
            {data && <p className="credits">{data.meta.attribution.join(" · ")}</p>}
          </div>
        </div>
      </main>
    </div>
  );
}
