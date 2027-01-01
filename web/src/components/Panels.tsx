// SPDX-License-Identifier: AGPL-3.0-only
import { useEffect, useRef, useState } from "react";
import { dataUrl } from "../data";
import { LANG_INFO, t, type Lang } from "../i18n";
import { IconChevron, IconPlay, IconStop } from "../icons";
import { playFile, speakWithDevice, stopSpeech } from "../speech";
import type { AppData, BriefDoc, Conflict, Credibility, Sounds, Story } from "../types";
import { engineMissing, listenTo, stopListening } from "../voice";

/** Chooses the server's sound file for a text in a language, in the voice the listener prefers. */
export type PickSound = (sounds: Sounds | undefined, lang: Lang) => string | undefined;

export function when(iso: string, lang: Lang): string {
  try {
    return new Intl.DateTimeFormat(LANG_INFO[lang].bcp47, { dateStyle: "medium", timeStyle: "short" }).format(new Date(iso));
  } catch {
    return iso;
  }
}

/** "12 minutes ago" in the app language. */
export function ago(iso: string, lang: Lang): string {
  const seconds = Math.round((Date.parse(iso) - Date.now()) / 1000);
  if (!Number.isFinite(seconds)) return iso;
  try {
    const rtf = new Intl.RelativeTimeFormat(LANG_INFO[lang].bcp47, { numeric: "auto", style: "short" });
    const abs = Math.abs(seconds);
    if (abs < 90) return rtf.format(Math.round(seconds / 60) || -1, "minute");
    if (abs < 3600 * 1.5) return rtf.format(Math.round(seconds / 60), "minute");
    if (abs < 86400 * 1.5) return rtf.format(Math.round(seconds / 3600), "hour");
    return rtf.format(Math.round(seconds / 86400), "day");
  } catch {
    return when(iso, lang);
  }
}

/** The headline in the app language when the AI has translated it, else the publisher's own. */
export function headline(item: { title: string; lang?: string; titles?: Record<string, string> }, lang: Lang): { text: string; translated: boolean } {
  // Readers of a headline's own language see it as its publisher wrote it.
  const text = lang === (item.lang ?? "en") ? undefined : item.titles?.[lang];
  return text ? { text, translated: true } : { text: item.title, translated: false };
}

export function Support({ value, lang }: { value: Credibility; lang: Lang }) {
  const f = value.factors;
  const detail = [
    f.independent_sources != null ? `${f.independent_sources} ${t(lang, "independent")}` : "",
    f.official_source ? t(lang, "official") : "",
    f.state_media_only ? t(lang, "stateOnly") : "",
  ].filter(Boolean);
  return (
    <div className={`support support-${value.level}`}>
      <span className="support-score">
        <span className="support-label">{t(lang, "credibility")}</span>
        <b>{value.score}</b>
        <span className="meter" aria-hidden="true"><i style={{ inlineSize: `${Math.max(4, Math.min(100, value.score))}%` }} /></span>
      </span>
      {detail.map((text) => <span key={text} className="support-fact">{text}</span>)}
    </div>
  );
}

function StoryCard({ story, lang, countryName, onCountry, sound }: { story: Story; lang: Lang; countryName: (c: string) => string; onCountry: (c: string) => void; sound?: string }) {
  const shown = headline(story, lang);
  const more = (story.report_count ?? 0) > 1 && story.reports;
  const [playing, setPlaying] = useState(false);
  const mine = useRef(false); // true while this card's reading is the one being played
  // A card that leaves the screen (another tab, another country) takes its reading with it:
  // otherwise it would go on with no button left to stop it.
  useEffect(() => () => {
    if (mine.current) stopListening();
  }, []);
  const listen = () => {
    if (playing) return stopListening();
    if (!sound) return;
    stopSpeech();
    setPlaying(true);
    mine.current = true;
    listenTo(sound, "report", () => {
      mine.current = false;
      setPlaying(false);
    });
  };
  return (
    <article className={`story story-${story.priority}`} id={`story-${story.id}`}>
      <header className="story-meta">
        {story.priority === "high" && !story.unverified && <span className="tag">{t(lang, "breaking")}</span>}
        {story.unverified && <span className="tag tag-unverified">{t(lang, "tagUnverified")}</span>}
        <time dateTime={story.updated} title={when(story.updated, lang)}>{ago(story.updated, lang)}</time>
        {sound && (
          <button type="button" className="listen listen-small" onClick={listen} aria-pressed={playing} aria-label={playing ? t(lang, "stop") : t(lang, "play")} title={playing ? t(lang, "stop") : t(lang, "play")}>
            {playing ? <IconStop /> : <IconPlay />}
          </button>
        )}
        <span className="places">
          {story.countries.map((code) => (
            <button key={code} type="button" className="place" onClick={() => onCountry(code)}>{countryName(code)}</button>
          ))}
        </span>
      </header>
      <h3 dir="auto" lang={shown.translated ? LANG_INFO[lang].bcp47 : "en"}>{shown.text}</h3>
      {/* The publisher's own words always stay visible next to a machine translation. */}
      {shown.translated && <p className="original" dir="auto" lang="en">{story.title}</p>}
      {story.unverified && <p className="unverified-note">{t(lang, "unverifiedInfo")}</p>}
      <Support value={story.credibility} lang={lang} />
      <p className="sources">
        {story.sources.map((s) => (
          <a key={s.id} href={s.url} target="_blank" rel="noopener noreferrer">{s.name}</a>
        ))}
      </p>
      {more && (
        <details className="reports">
          <summary><IconChevron /> {t(lang, "allReports")} <b>{story.report_count}</b></summary>
          <ul>
            {story.reports!.map((r) => (
              <li key={r.url}>
                <a href={r.url} target="_blank" rel="noopener noreferrer" dir="auto" lang="en">{r.title}</a>
                <span>{r.source}, <time dateTime={r.published} title={when(r.published, lang)}>{ago(r.published, lang)}</time></span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </article>
  );
}

export function Reports({ data, lang, country, query = "", onClear, onCountry, pick }: { data: AppData; lang: Lang; country: string | null; query?: string; onClear: () => void; onCountry: (c: string) => void; pick: PickSound }) {
  const name = (code: string) => data.stories.countries[code]?.names[lang] ?? data.stories.countries[code]?.names.en ?? code;
  const words = query.trim().toLowerCase().split(/\s+/).filter(Boolean);
  // Every word must occur somewhere in the headline (either language), a country's name or an outlet's name.
  const matches = (s: Story) => {
    const text = [s.title, s.titles?.[lang] ?? "", ...s.countries.map(name), ...s.sources.map((src) => src.name)].join(" ").toLowerCase();
    return words.every((word) => text.includes(word));
  };
  const list = data.stories.stories.filter((s) => (!country || s.countries.includes(country)) && (words.length === 0 || matches(s)));
  return (
    <section className="reports-panel">
      {(country || words.length > 0) && (
        <p className="filter">
          <b>{[country ? name(country) : "", query.trim()].filter(Boolean).join(" + ")}</b>
          <span>{list.length}</span>
          <button type="button" onClick={onClear}>{t(lang, "showAll")}</button>
        </p>
      )}
      {list.length === 0 && <p className="empty">{t(lang, "noReports")}</p>}
      {list.map((s) => (
        <StoryCard
          key={s.id} story={s} lang={lang} countryName={name} onCountry={onCountry}
          sound={pick(data.listen.stories[s.id], headline(s, lang).translated ? lang : "en")}
        />
      ))}
    </section>
  );
}

function spoken(doc: BriefDoc): string {
  return [doc.headline, ...doc.sections.flatMap((s) => [s.title, s.text])].filter(Boolean).join(". ");
}

export function BriefingPanel({ data, lang, onOpenStory, pick }: { data: AppData; lang: Lang; onOpenStory: (id: string) => void; pick: PickSound }) {
  const [playing, setPlaying] = useState(false);
  const [notice, setNotice] = useState("");
  const brief = data.briefing;
  useEffect(() => {
    setPlaying(false);
    setNotice("");
    return () => {
      stopSpeech();
      stopListening();
    };
  }, [lang, brief?.id]);
  if (!brief || !brief.texts.en) return <p className="empty">{t(lang, "noReports")}</p>;

  const translated = brief.texts[lang];
  const doc = translated ?? brief.texts.en;
  const voiceLang: Lang = translated ? lang : "en";
  const file = brief.audio[voiceLang];
  // The server's reading in the chosen voice; it exists a few minutes after a briefing appears.
  const read = data.listen.briefing?.id === brief.id ? pick(data.listen.briefing.audio, voiceLang) : undefined;
  const serverSpeaks = data.voices.some((v) => v.languages.includes(voiceLang));
  const toggle = () => {
    if (playing) {
      stopSpeech();
      stopListening();
      setPlaying(false);
      return;
    }
    setNotice("");
    const done = () => setPlaying(false);
    // Without a voice on this device there is nothing to fall back on: say so instead of staying silent.
    const silent = () => {
      setPlaying(false);
      setNotice(t(lang, serverSpeaks ? "soundComing" : "noEngine"));
    };
    if (read) {
      stopSpeech();
      setPlaying(true);
      listenTo(read, "briefing", (result) => {
        setPlaying(false);
        if (result === "failed") setNotice(t(lang, "testFailed"));
      });
    } else if (file) {
      stopListening();
      playFile(dataUrl(file), done);
      setPlaying(true);
    } else if (engineMissing()) {
      silent();
    } else if (speakWithDevice(spoken(doc), LANG_INFO[voiceLang].bcp47, done, silent)) {
      stopListening();
      setPlaying(true);
    } else {
      setNotice(t(lang, serverSpeaks ? "soundComing" : "noVoice"));
    }
  };
  const stories = new Map(data.stories.stories.map((s) => [s.id, s]));
  return (
    <section className="briefing">
      <header className="brief-head">
        <time dateTime={brief.generated_at} title={when(brief.generated_at, lang)}>{ago(brief.generated_at, lang)}</time>
        <button type="button" className="listen" onClick={toggle} aria-pressed={playing}>
          {playing ? <IconStop /> : <IconPlay />}
          {playing ? t(lang, "stop") : t(lang, "play")}
        </button>
      </header>
      {notice && <p className="warn">{notice}</p>}
      <div lang={LANG_INFO[voiceLang].bcp47} dir={LANG_INFO[voiceLang].rtl ? "rtl" : "ltr"}>
        <h2>{doc.headline}</h2>
        {doc.sections.map((section, i) => {
          const cited = section.story_ids.map((id) => stories.get(id)).filter((s): s is Story => Boolean(s));
          return (
            <div key={i} className="brief-section">
              {section.title && <h3>{section.title}</h3>}
              <p>{section.text}</p>
              {cited.length > 0 && (
                <p className="cites">
                  {cited.map((story) => (
                    <button key={story.id} type="button" className="cite" onClick={() => onOpenStory(story.id)}>
                      {story.sources[0]?.name ?? "↗"}{story.sources.length > 1 ? ` +${story.sources.length - 1}` : ""}
                    </button>
                  ))}
                </p>
              )}
            </div>
          );
        })}
      </div>
    </section>
  );
}

export function Conflicts({ data, lang, onPick, onOpenStory }: { data: AppData; lang: Lang; onPick: (c: Conflict) => void; onOpenStory: (id: string) => void }) {
  const [open, setOpen] = useState<string | null>(null);
  const stories = new Map(data.stories.stories.map((s) => [s.id, s]));
  const most = Math.max(1, ...data.conflicts.map((c) => c.report_count ?? c.story_count));
  return (
    <section className="conflicts">
      {data.conflicts.map((c) => {
        const count = c.report_count ?? c.story_count;
        return (
          <article key={c.id} className={`conflict${open === c.id ? " conflict-open" : ""}`}>
            <button
              type="button" className="conflict-head" aria-expanded={open === c.id}
              onClick={() => { setOpen(open === c.id ? null : c.id); onPick(c); }}
            >
              <span className="conflict-name">
                {c.names[lang] ?? c.names.en}
                {c.status === "auto" && <span className="auto-tag">{t(lang, "autoTag")}</span>}
              </span>
              {(c.intensity?.level ?? 0) > 0 && (
                <span className={`intensity intensity-${c.intensity!.level}`} title={`${t(lang, "intensity")}: ${c.intensity!.score}/100`}>
                  <span className="intensity-bars" aria-hidden="true">{[1, 2, 3, 4].map((n) => <i key={n} className={n <= c.intensity!.level ? "on" : ""} />)}</span>
                  {t(lang, `lvl${c.intensity!.level}` as "lvl1")}
                </span>
              )}
              <span className="conflict-count" title={t(lang, "reports48")}>{count}</span>
              <span className="volume" aria-hidden="true"><i style={{ inlineSize: `${count === 0 ? 0 : Math.max(3, (count / most) * 100)}%` }} /></span>
            </button>
            {open === c.id && (
              <div className="conflict-body">
                {c.intensity && c.intensity.level > 0 && (
                  <p className="intensity-parts num">
                    {t(lang, "intensity")} {c.intensity.score}/100 · {t(lang, "ipReports")} {c.intensity.factors.reports} · {t(lang, "ipOutlets")} {c.intensity.factors.outlets} · {t(lang, "ipUrgent")} {c.intensity.factors.urgent} · {t(lang, "ipViolent")} {c.intensity.factors.violent}
                  </p>
                )}
                {c.status === "unverified" && <p className="warn">{t(lang, "unverified")}</p>}
                {c.status === "auto" && <p className="warn">{t(lang, "autoAdded")}</p>}
                {c.timeline.length === 0 && <p className="empty">{t(lang, "noReports")}</p>}
                <ol className="timeline">
                  {c.timeline.map((e) => {
                    const shown = headline(stories.get(e.story_id) ?? { title: e.title }, lang);
                    return (
                      <li key={e.story_id} className={`tl-${e.priority}`}>
                        <time dateTime={e.time} title={when(e.time, lang)}>{ago(e.time, lang)}</time>
                        <button type="button" className="link" onClick={() => onOpenStory(e.story_id)} dir="auto" lang={shown.translated ? LANG_INFO[lang].bcp47 : "en"}>
                          {shown.text}
                        </button>
                      </li>
                    );
                  })}
                </ol>
              </div>
            )}
          </article>
        );
      })}
    </section>
  );
}

const GOVERNMENT_ORDER = ["us", "gb", "de", "ca"];
const FLAG_TEXT = { ordered_departure: "flagOrdered", authorized_departure: "flagAuthorized", leave_now: "flagLeave", embassy_closed: "flagClosed" } as const;
type FlagName = keyof typeof FLAG_TEXT;
const isFlag = (name: string | undefined): name is FlagName => Boolean(name && name in FLAG_TEXT);

/** What governments tell their own people about other countries, and what they did about their embassy staff. */
export function Signs({ data, lang }: { data: AppData; lang: Lang }) {
  const adv = data.advisories;
  if (!adv) return <p className="empty">{t(lang, "noReports")}</p>;
  const name = (names: Record<string, string> | undefined) => names?.[lang] ?? names?.en ?? "";
  const government = (id: string) => name(adv.governments[id]?.names) || id.toUpperCase();
  const recent = adv.events.slice(0, 30);
  return (
    <section className="signs">
      <p className="signs-note">{t(lang, "signsNotForecast")}</p>
      <h3 className="signs-title">{t(lang, "signsRecent")}</h3>
      {recent.length === 0 && <p className="empty">{t(lang, "signsNone")}</p>}
      <ul className="sign-events">
        {recent.map((event, i) => (
          <li key={`${event.time}-${event.gov}-${event.code}-${i}`} className={event.kind === "lowered" ? "sign-down" : "sign-up"}>
            <time dateTime={event.time} title={when(event.time, lang)}>{ago(event.time, lang)}</time>
            <b>{name(event.names)}</b>
            <a href={event.url || adv.governments[event.gov]?.home} target="_blank" rel="noopener noreferrer">
              {government(event.gov)}: {event.kind === "flag" && isFlag(event.flag)
                ? t(lang, FLAG_TEXT[event.flag])
                : <>{t(lang, event.kind === "lowered" ? "evLowered" : "evRaised")} <span className="num">{event.from} → {event.to}</span></>}
            </a>
          </li>
        ))}
      </ul>
      <h3 className="signs-title">{t(lang, "signsNow")}</h3>
      {adv.countries.map((row) => {
        const flags = GOVERNMENT_ORDER.flatMap((id) => (row.levels[id]?.flags ?? []).filter(isFlag).map((flag) => ({ id, flag })));
        return (
          <article key={row.code} className="sign">
            <header>
              <h4>{name(row.names)}</h4>
              <span className="num sign-score">{row.score}</span>
            </header>
            <p className="sign-levels">
              {GOVERNMENT_ORDER.filter((id) => row.levels[id]).map((id) => {
                const entry = row.levels[id];
                return (
                  <a key={id} href={entry.url || adv.governments[id]?.home} target="_blank" rel="noopener noreferrer" className={`chip chip-${Math.max(0, Math.min(3, entry.level))}`}>
                    {government(id)} <b className="num">{entry.level}</b>{entry.partial && <i> {t(lang, "partial")}</i>}
                  </a>
                );
              })}
            </p>
            {flags.length > 0 && (
              <p className="sign-flags">
                {flags.map(({ id, flag }) => (
                  <span key={id + flag} className={`tag ${flag === "ordered_departure" || flag === "embassy_closed" ? "" : "tag-unverified"}`}>{government(id)}: {t(lang, FLAG_TEXT[flag])}</span>
                ))}
              </p>
            )}
          </article>
        );
      })}
    </section>
  );
}

const MARKET_GROUPS = { indices: "mIndices", volatility: "mVolatility", energy: "mEnergy", rates: "mRates", fx: "mFx" } as const;

/** The last days of a figure as a small line. */
function Spark({ values, up }: { values: number[]; up: boolean }) {
  if (values.length < 2) return <span className="spark" />;
  const low = Math.min(...values);
  const span = Math.max(...values) - low || 1;
  const points = values.map((v, i) => `${((i / (values.length - 1)) * 78 + 1).toFixed(1)},${(21 - ((v - low) / span) * 18).toFixed(1)}`).join(" ");
  return <svg className={`spark ${up ? "spark-up" : "spark-down"}`} viewBox="0 0 80 24" aria-hidden="true"><polyline points={points} fill="none" strokeWidth="1.6" strokeLinejoin="round" strokeLinecap="round" /></svg>;
}

/** Daily market figures: every number with the day it is from. */
export function MarketsPanel({ data, lang }: { data: AppData; lang: Lang }) {
  const markets = data.markets;
  if (!markets || markets.groups.length === 0) return <p className="empty">{t(lang, "noReports")}</p>;
  const number = (value: number, digits: number) => new Intl.NumberFormat(LANG_INFO[lang].bcp47, { minimumFractionDigits: digits, maximumFractionDigits: digits }).format(value);
  return (
    <section className="markets">
      {markets.groups.map((group) => (
        <div key={group.id} className="market-group">
          <h3 className="signs-title">{group.id in MARKET_GROUPS ? t(lang, MARKET_GROUPS[group.id as keyof typeof MARKET_GROUPS]) : group.id}</h3>
          {group.items.map((item) => {
            const up = (item.change ?? 0) >= 0;
            return (
              <div key={item.id} className="market" dir="ltr">
                <span className="market-name">{item.name}</span>
                <Spark values={item.series} up={up} />
                <span className="market-value num">{number(item.value, item.digits)}{item.unit && <i> {item.unit}</i>}</span>
                <span className={`market-change num ${up ? "market-up" : "market-down"}`}>{item.change == null ? "" : `${up ? "+" : "−"}${number(Math.abs(item.change), 2)}%`}</span>
                <time className="market-date num" dateTime={item.date}>{item.date.slice(5)}</time>
              </div>
            );
          })}
        </div>
      ))}
    </section>
  );
}
