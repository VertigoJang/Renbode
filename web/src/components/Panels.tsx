// SPDX-License-Identifier: AGPL-3.0-only
import { useEffect, useState } from "react";
import { dataUrl } from "../data";
import { LANG_INFO, t, type Lang } from "../i18n";
import { playFile, speakWithDevice, stopSpeech } from "../speech";
import type { AppData, BriefDoc, Conflict, Credibility, Story } from "../types";

function when(iso: string, lang: Lang): string {
  try {
    return new Intl.DateTimeFormat(LANG_INFO[lang].bcp47, { dateStyle: "medium", timeStyle: "short" }).format(new Date(iso));
  } catch {
    return iso;
  }
}

export function Support({ value, lang }: { value: Credibility; lang: Lang }) {
  const f = value.factors;
  const detail = [
    f.independent_sources != null ? `${f.independent_sources} ${t(lang, "independent")}` : "",
    f.official_source ? t(lang, "official") : "",
    f.state_media_only ? t(lang, "stateOnly") : "",
  ].filter(Boolean).join(" · ");
  return (
    <span className={`support support-${value.level}`} title={t(lang, "notProof")}>
      <b>{t(lang, "credibility")} {value.score}</b>
      <span>{detail}</span>
    </span>
  );
}

function StoryCard({ story, lang, countryName }: { story: Story; lang: Lang; countryName: (c: string) => string }) {
  return (
    <article className={`card priority-${story.priority}`} id={`story-${story.id}`}>
      <header>
        {story.priority === "high" && <span className="tag">{t(lang, "breaking")}</span>}
        <time dateTime={story.updated}>{when(story.updated, lang)}</time>
        <span className="places">{story.countries.map(countryName).join(", ")}</span>
      </header>
      {/* Headlines stay in the publisher's own words and language. */}
      <h3 dir="auto" lang="en">{story.title}</h3>
      <Support value={story.credibility} lang={lang} />
      <p className="sources">
        {t(lang, "sources")}:{" "}
        {story.sources.map((s, i) => (
          <span key={s.id}>
            {i > 0 && ", "}
            <a href={s.url} target="_blank" rel="noopener noreferrer">{s.name}</a>
          </span>
        ))}
      </p>
      {story.reports && (story.report_count ?? 0) > 1 && (
        <details className="reports">
          <summary>{t(lang, "allReports")} ({story.report_count})</summary>
          <ul>
            {story.reports.map((r) => (
              <li key={r.url}>
                <a href={r.url} target="_blank" rel="noopener noreferrer" dir="auto" lang="en">{r.title}</a>
                <span> — {r.source} · <time dateTime={r.published}>{when(r.published, lang)}</time></span>
              </li>
            ))}
          </ul>
        </details>
      )}
    </article>
  );
}

export function Reports({ data, lang, country, onClear }: { data: AppData; lang: Lang; country: string | null; onClear: () => void }) {
  const name = (code: string) => data.stories.countries[code]?.names[lang] ?? data.stories.countries[code]?.names.en ?? code;
  const list = country ? data.stories.stories.filter((s) => s.countries.includes(country)) : data.stories.stories;
  return (
    <section>
      {country && (
        <p className="filter">
          <b>{name(country)}</b>
          <button type="button" onClick={onClear}>{t(lang, "showAll")}</button>
        </p>
      )}
      <p className="hint">{t(lang, "notProof")}</p>
      {list.length === 0 && <p className="empty">{t(lang, "noReports")}</p>}
      {list.map((s) => <StoryCard key={s.id} story={s} lang={lang} countryName={name} />)}
    </section>
  );
}

function spoken(doc: BriefDoc): string {
  return [doc.headline, ...doc.sections.flatMap((s) => [s.title, s.text])].filter(Boolean).join(". ");
}

export function BriefingPanel({ data, lang, onOpenStory }: { data: AppData; lang: Lang; onOpenStory: (id: string) => void }) {
  const [playing, setPlaying] = useState(false);
  const [notice, setNotice] = useState("");
  const brief = data.briefing;
  useEffect(() => {
    stopSpeech();
    setPlaying(false);
    setNotice("");
    return stopSpeech;
  }, [lang, brief?.id]);
  if (!brief || !brief.texts.en) return <p className="empty">{t(lang, "noReports")}</p>;

  const translated = brief.texts[lang];
  const doc = translated ?? brief.texts.en;
  const voiceLang: Lang = translated ? lang : "en";
  const file = brief.audio[voiceLang];
  const toggle = () => {
    if (playing) {
      stopSpeech();
      setPlaying(false);
      return;
    }
    const done = () => setPlaying(false);
    if (file) {
      playFile(dataUrl(file), done);
      setPlaying(true);
    } else if (speakWithDevice(spoken(doc), LANG_INFO[voiceLang].bcp47, done)) {
      setPlaying(true);
    } else {
      setNotice(t(lang, "noVoice"));
    }
  };
  const titles = new Map(data.stories.stories.map((s) => [s.id, s.title]));
  return (
    <section className="briefing">
      <p className="hint">{brief.ai_generated ? t(lang, "aiWritten") : t(lang, "notAi")}</p>
      {!translated && lang !== "en" && <p className="hint">{t(lang, "noTranslation")}</p>}
      <div className="player">
        <button type="button" className="play" onClick={toggle} aria-pressed={playing}>
          {playing ? `■ ${t(lang, "stop")}` : `▶ ${t(lang, "play")}`}
        </button>
        <span>{file ? t(lang, "serverVoice") : t(lang, "deviceVoice")} · {LANG_INFO[voiceLang].name}</span>
      </div>
      {notice && <p className="warn">{notice}</p>}
      <div lang={LANG_INFO[voiceLang].bcp47} dir={LANG_INFO[voiceLang].rtl ? "rtl" : "ltr"}>
        <h2>{doc.headline}</h2>
        {doc.sections.map((section, i) => (
          <div key={i} className="brief-section">
            {section.title && <h3>{section.title}</h3>}
            <p>{section.text}</p>
            {section.story_ids.filter((id) => titles.has(id)).map((id, n) => (
              <button key={id} type="button" className="cite" onClick={() => onOpenStory(id)} title={titles.get(id)}>[{n + 1}]</button>
            ))}
          </div>
        ))}
      </div>
      <p className="stamp">{t(lang, "updated")}: {when(brief.generated_at, lang)}</p>
    </section>
  );
}

export function Conflicts({ data, lang, onPick, onOpenStory }: { data: AppData; lang: Lang; onPick: (c: Conflict) => void; onOpenStory: (id: string) => void }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <section>
      {data.conflicts.map((c) => (
        <article key={c.id} className="card">
          <button
            type="button" className="conflict-head" aria-expanded={open === c.id}
            onClick={() => { setOpen(open === c.id ? null : c.id); onPick(c); }}
          >
            <b>
              {c.names[lang] ?? c.names.en}
              {c.status === "auto" && <span className="auto-tag">{t(lang, "autoTag")}</span>}
            </b>
            <span className="count">{c.report_count ?? c.story_count}</span>
          </button>
          {open === c.id && (
            <div>
              {c.status === "unverified" && <p className="warn">{t(lang, "unverified")}</p>}
              {c.status === "auto" && <p className="warn">{t(lang, "autoAdded")}</p>}
              <h4>{t(lang, "timeline")}</h4>
              {c.timeline.length === 0 && <p className="empty">{t(lang, "noReports")}</p>}
              <ol className="timeline">
                {c.timeline.map((e) => (
                  <li key={e.story_id}>
                    <time dateTime={e.time}>{when(e.time, lang)}</time>
                    <button type="button" className="link" onClick={() => onOpenStory(e.story_id)} lang="en" dir="auto">{e.title}</button>
                  </li>
                ))}
              </ol>
            </div>
          )}
        </article>
      ))}
    </section>
  );
}

export function Aircraft({ data, lang }: { data: AppData; lang: Lang }) {
  const planes = data.aircraft?.aircraft ?? [];
  return (
    <section>
      <p className="hint">{t(lang, "aircraftNote")}</p>
      {planes.length === 0 && <p className="empty">{t(lang, "noReports")}</p>}
      <table className="planes">
        <tbody>
          {planes.slice(0, 200).map((p) => (
            <tr key={p.hex}>
              <td><b>{p.callsign || p.hex}</b></td>
              <td>{p.type}</td>
              <td>{p.on_ground ? t(lang, "ground") : p.altitude_ft != null ? `${p.altitude_ft.toLocaleString()} ft` : "—"}</td>
              <td>{p.speed_kt != null ? `${Math.round(p.speed_kt)} kt` : "—"}</td>
            </tr>
          ))}
        </tbody>
      </table>
      {data.aircraft && <p className="stamp">{data.aircraft.attribution} · {t(lang, "updated")}: {when(data.aircraft.generated_at, lang)}</p>}
    </section>
  );
}
