# SPDX-License-Identifier: AGPL-3.0-only
"""Spoken alerts made on the server, so that a listener's device needs no voice of its own.

For every alert the server writes one short sound file per voice and language:

    <out>/audio/alerts/<hash>.<voice>.<language>.<mp3|wav>

and names them in alerts.json (`audio`: voice -> language -> path, and `voices` at the top).
The app plays the file of the voice the listener chose and falls back to another server voice,
then to the device's own voice, then to a chime.

Every voice also gets one fixed sentence per language (<out>/audio/test/..., named in `voices`
as `test`), so that a listener can try a voice at any time, also when there is no alert.

Local voices also read what a listener may ask for by pressing "listen": the whole briefing and
each report's headline (<out>/audio/read/..., named in listen.json). tts.json's `listen` entry
narrows that: {"briefing": ["ko", "en"], "stories": true, "max_stories": 60}. `briefing` and
`stories` are each true (every language of the voice), false, or a list of languages;
`languages` narrows both at once.
The speech model does not read these: its daily allowance is kept for alerts.

Voices come from tts.json (`voices`). Two kinds:

  command   a local engine. It gets one JSON document on standard input,
                {"jobs": [{"lang": "ko", "text": "...", "out": "/path/x.mp3", "voice": "F1"}, ...]}
            and must write each file completely or not at all (write beside it, then rename).
            Jobs of all voices that share a command go to one process, so a model is loaded once.
  gemini    Google's speech model, with the key the pipeline already has. The free allowance is
            a few requests a day, so it is meant for one language and has a daily stop.

The file name is a hash of voice, language and text: a changed headline gets a new file, and a
file that exists is never made again. Making files is its own stage ("speech") with its own
memory limit; the news stage only looks which files exist and asks for the stage when some are
missing.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import urllib.error
import urllib.request
import wave
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path

from . import briefing as briefing_mod
from .config import LANGUAGES, USER_AGENT, Settings

FOLDER = "audio/alerts"
VOICE_ID = re.compile(r"^[a-z0-9]{1,12}$")
GEMINI_HOST = "generativelanguage.googleapis.com"
GEMINI_URL = "https://" + GEMINI_HOST + "/v1beta/models/{model}:generateContent"
READ_FOLDER = "audio/read"
TEST_FOLDER = "audio/test"
# The sentence a listener hears when trying a voice.
TEST_TEXT: dict[str, str] = {
    "en": "This is a sound test. Breaking reports will be read to you in this voice.",
    "ko": "음성 시험입니다. 속보가 들어오면 이 목소리로 알려 드립니다.",
    "de": "Dies ist ein Tontest. Eilmeldungen werden Ihnen mit dieser Stimme vorgelesen.",
    "ja": "音声のテストです。速報が入ると、この声でお知らせします。",
    "fr": "Ceci est un essai sonore. Les dernières nouvelles vous seront lues avec cette voix.",
    "zh": "这是语音测试。有突发新闻时，将用这个声音为您播报。",
    "ru": "Это проверка звука. Срочные сообщения будут зачитаны этим голосом.",
    "es": "Esta es una prueba de sonido. Las noticias de última hora se leerán con esta voz.",
    "pt": "Este é um teste de som. As notícias urgentes serão lidas com esta voz.",
    "ar": "هذا اختبار للصوت. ستُقرأ الأخبار العاجلة بهذا الصوت.",
}
# The greeting a listener hears when the app is opened with sound on. One fixed sentence per
# language, made once for every voice and kept beside the test sentences.
WELCOME_TEXT: dict[str, str] = {
    "en": "Welcome to Renbode. Reports on conflicts around the world, as they come in.",
    "ko": "렌보더에 오신 것을 환영합니다. 세계 분쟁 소식을 들어오는 대로 전해 드립니다.",
    "de": "Willkommen bei Renbode. Meldungen zu Konflikten weltweit, sobald sie eintreffen.",
    "ja": "Renbodeへようこそ。世界の紛争に関する報道を、届きしだいお伝えします。",
    "fr": "Bienvenue sur Renbode. Les informations sur les conflits dans le monde, dès qu’elles arrivent.",
    "zh": "欢迎使用 Renbode。世界各地的冲突报道，一有消息即为您播报。",
    "ru": "Добро пожаловать в Renbode. Сообщения о конфликтах по всему миру — по мере поступления.",
    "es": "Bienvenido a Renbode. Noticias sobre conflictos en todo el mundo, en cuanto llegan.",
    "pt": "Bem-vindo ao Renbode. Notícias sobre conflitos em todo o mundo, assim que chegam.",
    "ar": "مرحبًا بك في Renbode. أخبار النزاعات حول العالم فور ورودها.",
}
# Spoken before and after the headline. {n} is the number of outlets.
PHRASES: dict[str, tuple[str, str]] = {
    "en": ("Breaking.", "Reported by {n} outlets."),
    "ko": ("속보.", "{n}개 언론사 보도."),
    "de": ("Eilmeldung.", "{n} Redaktionen berichten."),
    "ja": ("速報。", "{n}社が報道。"),
    "fr": ("Dernière minute.", "Rapporté par {n} rédactions."),
    "zh": ("突发。", "{n}家媒体报道。"),
    "ru": ("Срочно.", "Сообщают редакции: {n}."),
    "es": ("Última hora.", "Lo informan {n} medios."),
    "pt": ("Urgente.", "Noticiado por {n} veículos."),
    "ar": ("عاجل.", "أوردته {n} وسائل إعلام."),
}
# Said instead of "Breaking." when only observers report it and no newsroom yet.
UNVERIFIED: dict[str, str] = {
    "en": "Unverified report.", "ko": "미확인 소식.", "de": "Unbestätigte Meldung.", "ja": "未確認情報。",
    "fr": "Information non confirmée.", "zh": "未经证实的消息。", "ru": "Неподтверждённое сообщение.",
    "es": "Información sin confirmar.", "pt": "Informação não confirmada.", "ar": "خبر غير مؤكد.",
}


@dataclass
class Voice:
    id: str
    languages: list[str]
    command: list[str] = field(default_factory=list)
    style: str = ""                      # what a command engine is told to sound like (its own name for it)
    env: dict[str, str] = field(default_factory=dict)
    api: str = ""                        # "gemini" or empty
    model: str = ""
    speaker: str = ""
    max_per_day: int = 10

    @property
    def extension(self) -> str:
        return "wav" if self.api else "mp3"


@dataclass
class Job:
    alert: dict
    voice: Voice
    lang: str
    text: str
    path: Path


def load_voices(path: Path) -> list[Voice]:
    """Reads the `voices` list. An entry that makes no sense is left out rather than guessed at."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    voices: list[Voice] = []
    for entry in data.get("voices", []) if isinstance(data, dict) else []:
        if not isinstance(entry, dict) or not VOICE_ID.match(str(entry.get("id", ""))):
            continue
        if any(v.id == entry["id"] for v in voices):
            continue
        languages = [code for code in entry.get("languages", []) if code in LANGUAGES]
        command = entry.get("command") or []
        api = str(entry.get("api", ""))
        if not languages or (api not in ("", "gemini")):
            continue
        if not api and not (isinstance(command, list) and command and all(isinstance(part, str) for part in command)):
            continue
        env = entry.get("env") or {}
        voices.append(Voice(
            id=entry["id"], languages=languages, command=list(command) if not api else [],
            style=str(entry.get("style", "")), env={str(k): str(v) for k, v in env.items()} if isinstance(env, dict) else {},
            api=api, model=str(entry.get("model", "")), speaker=str(entry.get("speaker", "")),
            max_per_day=_whole(entry.get("max_per_day"), 10),
        ))
    return voices


def _whole(value: object, default: int) -> int:
    try:
        return max(0, int(value))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def usable(voices: list[Voice], settings: Settings) -> list[Voice]:
    """Voices that can work on this machine now: the engine's program is there, or the key is Google's."""
    found = []
    for voice in voices:
        if voice.api == "gemini":
            # The key goes to Google only when it is a Google key.
            if voice.model and settings.llm_api_key and GEMINI_HOST in settings.llm_base_url:
                found.append(voice)
        elif shutil.which(voice.command[0]):
            found.append(voice)
    return found


def test_file(voice: Voice, lang: str) -> str:
    """Where the voice's fixed sentence in this language is kept, below the data folder."""
    return f"{TEST_FOLDER}/{file_stem(voice, lang, TEST_TEXT[lang])}.{voice.extension}"


def welcome_file(voice: Voice, lang: str) -> str:
    """Where the voice's greeting in this language is kept (the same folder as the test sentences)."""
    return f"{TEST_FOLDER}/{file_stem(voice, lang, WELCOME_TEXT[lang])}.{voice.extension}"


def listing(voices: list[Voice], out_dir: Path | None = None) -> list[dict]:
    """What alerts.json says about the voices; with `out_dir`, also which test sentences exist."""
    found = []
    for voice in voices:
        entry: dict = {"id": voice.id, "languages": voice.languages}
        if out_dir is not None:
            tests = {lang: test_file(voice, lang) for lang in voice.languages if (out_dir / test_file(voice, lang)).is_file()}
            if tests:
                entry["test"] = tests
            greetings = {lang: welcome_file(voice, lang) for lang in voice.languages if (out_dir / welcome_file(voice, lang)).is_file()}
            if greetings:
                entry["welcome"] = greetings
        found.append(entry)
    return found


def test_jobs(out_dir: Path, voices: list[Voice], greetings: bool = True) -> list[Job]:
    """The test sentences and greetings still to be made: every voice's first language before the others."""
    missing: list[tuple[tuple[int, int], Job]] = []
    for voice_place, voice in enumerate(voices):
        for lang_place, lang in enumerate(voice.languages):
            path = out_dir / test_file(voice, lang)
            if not path.is_file():
                missing.append(((lang_place, voice_place), Job({}, voice, lang, TEST_TEXT[lang], path)))
            greeting = out_dir / welcome_file(voice, lang)
            if greetings and not greeting.is_file():
                missing.append(((lang_place, voice_place), Job({}, voice, lang, WELCOME_TEXT[lang], greeting)))
    return [job for _, job in sorted(missing, key=lambda pair: pair[0])]


def _headline(item: dict, lang: str, outlets: int) -> str | None:
    """The headline as a sentence, with how many outlets report it; None while it is not translated."""
    headline = item.get("title", "") if lang == item.get("lang", "en") else (item.get("titles") or {}).get(lang, "")
    headline = " ".join(str(headline).split())
    if not headline or lang not in PHRASES:
        return None
    if headline[-1] not in ".!?。！？؟…":
        headline += "。" if lang in ("ja", "zh") else "."
    return f"{headline} {PHRASES[lang][1].format(n=outlets)}" if outlets >= 2 else headline


def alert_text(alert: dict, lang: str) -> str | None:
    """What is said for this alert in this language, or None while its headline is not translated."""
    if alert.get("kind"):   # a notice: its own sentence after the word for it, nothing about outlets
        from . import notices
        said = alert.get("title", "") if lang == alert.get("lang", "en") else (alert.get("titles") or {}).get(lang, "")
        return f"{notices.words()[lang]['notice']} {said}" if said else None
    said = _headline(alert, lang, alert.get("outlets") or 0)
    return f"{UNVERIFIED[lang] if alert.get('unverified') else PHRASES[lang][0]} {said}" if said else None


def story_text(story: dict, lang: str) -> str | None:
    """What is read when a listener asks to hear a report: its headline and how many outlets carry it."""
    if story.get("unverified"):  # say so first; "N outlets report it" would be untrue
        said = _headline(story, lang, 0)
        return f"{UNVERIFIED[lang]} {said}" if said else None
    return _headline(story, lang, len(story.get("sources") or []))


@dataclass
class Listen:
    """What local voices read on request (tts.json, `listen`). Without the entry: everything."""
    briefing: bool = True
    stories: bool = True
    languages: list[str] | None = None            # both kinds only in these
    max_stories: int = 60
    briefing_languages: list[str] | None = None   # the briefing only in these
    story_languages: list[str] | None = None      # the reports only in these

    def reads(self, kind: str, lang: str) -> bool:
        only = self.briefing_languages if kind == "briefing" else self.story_languages
        return (self.languages is None or lang in self.languages) and (only is None or lang in only)


def load_listen(path: Path) -> Listen:
    try:
        entry = json.loads(path.read_text(encoding="utf-8")).get("listen")
    except (OSError, ValueError, AttributeError):
        entry = None
    if not isinstance(entry, dict):
        return Listen()
    def codes(value: object) -> list[str] | None:
        return [code for code in value if code in LANGUAGES] if isinstance(value, list) else None

    return Listen(briefing=entry.get("briefing") is not False, stories=entry.get("stories") is not False,
                  languages=codes(entry.get("languages")), max_stories=_whole(entry.get("max_stories"), 60),
                  briefing_languages=codes(entry.get("briefing")), story_languages=codes(entry.get("stories")))


def _read_json(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def reading(out_dir: Path, voices: list[Voice], listen: Listen) -> tuple[dict, list[Job]]:
    """What can be heard on request, from the briefing and the reports that are published now.
    Returns the list for listen.json (the files that exist) and the files still to be made:
    every voice's first language before the others, the briefing before the reports, and the
    reports in the order of their weight."""
    doc: dict = {"briefing": None, "stories": {}}
    missing: list[tuple[tuple, Job]] = []
    asked: set[Path] = set()
    local = [voice for voice in voices if not voice.api]

    def look(text: str | None, voice: Voice, voice_place: int, lang: str, lang_place: int, found: dict, order: tuple) -> None:
        if not text:
            return
        name = f"{READ_FOLDER}/{file_stem(voice, lang, text)}.{voice.extension}"
        if (out_dir / name).is_file():
            found.setdefault(voice.id, {})[lang] = name
        elif out_dir / name not in asked:
            asked.add(out_dir / name)
            missing.append(((min(lang_place, 1), *order, lang_place, voice_place), Job({}, voice, lang, text, out_dir / name)))

    def languages(voice: Voice, kind: str) -> list[tuple[int, str]]:
        return [(place, lang) for place, lang in enumerate(voice.languages) if listen.reads(kind, lang)]

    brief = _read_json(out_dir / "briefing.json")
    texts = brief.get("texts") if isinstance(brief.get("texts"), dict) else {}
    if listen.briefing and local and brief.get("id") and texts:
        found: dict = {}
        for voice_place, voice in enumerate(local):
            for lang_place, lang in languages(voice, "briefing"):
                page = texts.get(lang)
                if isinstance(page, dict) and page.get("headline") and isinstance(page.get("sections"), list):
                    look(briefing_mod.spoken_text(page), voice, voice_place, lang, lang_place, found, (0, 0))
        doc["briefing"] = {"id": brief["id"], "audio": found}
    if listen.stories and local:
        stories = [story for story in _read_json(out_dir / "stories.json").get("stories", []) if isinstance(story, dict) and story.get("id")]
        stories.sort(key=lambda story: str(story.get("updated", "")), reverse=True)                        # the newest first,
        stories.sort(key=lambda story: (story.get("priority") != "high", -(story.get("report_count") or 0)))  # behind the weightier
        for rank, story in enumerate(stories[:listen.max_stories]):
            found = {}
            for voice_place, voice in enumerate(local):
                for lang_place, lang in languages(voice, "stories"):
                    look(story_text(story, lang), voice, voice_place, lang, lang_place, found, (1, rank))
            if found:
                doc["stories"][story["id"]] = found
    return doc, [job for _, job in sorted(missing, key=lambda pair: pair[0])]


def file_stem(voice: Voice, lang: str, text: str) -> str:
    digest = hashlib.sha256(f"{voice.id}\n{voice.style}{voice.model}{voice.speaker}\n{lang}\n{text}".encode("utf-8")).hexdigest()[:16]
    return f"{digest}.{voice.id}.{lang}"


def attach(out_dir: Path, alerts: list[dict], voices: list[Voice]) -> list[Job]:
    """Writes into each alert which sound files exist, and returns the ones still to be made:
    the newest alert first, and within an alert the first language of every voice before the second."""
    folder = out_dir / FOLDER
    missing: list[tuple[tuple[int, int, int], Job]] = []
    asked: set[Path] = set()  # two alerts with the same words share one file
    order = sorted(range(len(alerts)), key=lambda i: str(alerts[i].get("time", "")), reverse=True)
    rank = {index: place for place, index in enumerate(order)}
    for index, alert in enumerate(alerts):
        found: dict[str, dict[str, str]] = {}
        for voice_place, voice in enumerate(voices):
            for lang_place, lang in enumerate(voice.languages):
                text = alert_text(alert, lang)
                if text is None:
                    continue
                name = f"{file_stem(voice, lang, text)}.{voice.extension}"
                if (folder / name).is_file():
                    found.setdefault(voice.id, {})[lang] = f"{FOLDER}/{name}"
                elif folder / name not in asked:
                    asked.add(folder / name)
                    missing.append(((rank[index], lang_place, voice_place), Job(alert, voice, lang, text, folder / name)))
        if found:
            alert["audio"] = found
        else:
            alert.pop("audio", None)
    return [job for _, job in sorted(missing, key=lambda pair: pair[0])]


def prune(out_dir: Path, alerts: list[dict], now: float | None = None, voices: list[Voice] | None = None,
          listen: dict | None = None) -> int:
    """Deletes sound files no alert names any more. A file made in the last few minutes stays:
    the news stage may not have listed its alert yet. With `voices`, test sentences of voices
    that are gone (or whose sentence changed) are deleted too; with `listen` (what listen.json
    names), readings of a briefing or a report that is no longer published."""
    wanted = {path.rsplit("/", 1)[-1] for alert in alerts for by_lang in (alert.get("audio") or {}).values() for path in by_lang.values()}
    folders = [(out_dir / FOLDER, wanted)]
    if voices is not None:
        folders.append((out_dir / TEST_FOLDER, {name(voice, lang).rsplit("/", 1)[-1] for voice in voices for lang in voice.languages for name in (test_file, welcome_file)}))
    if listen is not None:
        named = [((listen.get("briefing") or {}).get("audio") or {})] + list((listen.get("stories") or {}).values())
        folders.append((out_dir / READ_FOLDER, {path.rsplit("/", 1)[-1] for by_voice in named for by_lang in by_voice.values() for path in by_lang.values()}))
    removed = 0
    limit = (now if now is not None else time.time()) - 600
    for folder, keep in folders:
        if not folder.is_dir():
            continue
        for file in folder.iterdir():
            if file.is_file() and file.name not in keep and file.stat().st_mtime < limit:
                file.unlink(missing_ok=True)
                removed += 1
    return removed


# ---- engines -------------------------------------------------------------------------------------
def engine_env(extra: dict[str, str]) -> dict[str, str]:
    """The engine is somebody else's program: it gets no key and one processor thread."""
    env = {name: value for name, value in os.environ.items() if not name.startswith("RENBODE_LLM")}
    env.update({"OMP_NUM_THREADS": "1", "HF_HUB_OFFLINE": "1", "PYTHONDONTWRITEBYTECODE": "1"})
    env.update(extra)
    return env


def run_command(jobs: list[Job], timeout: float, run=subprocess.run) -> str | None:
    """One process for all jobs of one command. Returns an error text, or None."""
    voice = jobs[0].voice
    document = {"jobs": [{"lang": job.lang, "text": job.text, "out": str(job.path), "voice": job.voice.style} for job in jobs]}
    env: dict[str, str] = {}
    for job in jobs:
        env.update(job.voice.env)
    try:
        done = run(voice.command, input=json.dumps(document, ensure_ascii=False).encode("utf-8"), env=engine_env(env),
                   timeout=max(5.0, timeout), capture_output=True, check=False)
    except subprocess.TimeoutExpired:
        return "engine stopped: out of time for this run"
    except OSError as exc:
        return f"engine did not start: {type(exc).__name__}: {exc}"[:200]
    if done.returncode != 0:
        tail = (done.stderr or b"").decode("utf-8", "replace").strip().splitlines()
        # Renbode's own engine says "model ready" once it can work; after that a failure is the text's.
        loaded = f" {LOADED}" if any(line.startswith("model ready") for line in tail) else ""
        return f"engine ended with {done.returncode}{loaded}: {tail[-1] if tail else ''}"[:200]
    return None


def engine_down(error: str | None, made: int) -> bool:
    """True when the engine itself did not work (it did not start, ran out of time, or ended with
    an error without making a single file). Then no file has had its chance: a model that cannot
    be loaded for ten minutes must not make every waiting file count as hopeless."""
    return bool(error) and ("out of time" in error or "did not start" in error or (made == 0 and LOADED not in error))


def as_wav(data: bytes) -> bytes:
    """The speech model answers with a WAV file or with bare 16-bit samples at 24 kHz."""
    if data[:4] == b"RIFF":
        return data
    import io

    out = io.BytesIO()
    with wave.open(out, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(24000)
        handle.writeframes(data)
    return out.getvalue()


def ask_gemini(settings: Settings, voice: Voice, text: str, fetch=urllib.request.urlopen) -> bytes:
    config: dict = {"responseModalities": ["AUDIO"]}
    if voice.speaker:
        config["speechConfig"] = {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice.speaker}}}
    body = {"contents": [{"parts": [{"text": text}]}], "generationConfig": config}  # the text alone: anything else is read aloud too
    request = urllib.request.Request(
        GEMINI_URL.format(model=voice.model), data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "x-goog-api-key": settings.llm_api_key, "User-Agent": USER_AGENT})
    with fetch(request, timeout=90) as reply:
        answer = json.load(reply)
    part = answer["candidates"][0]["content"]["parts"][0]["inlineData"]
    data = base64.b64decode(part["data"])
    if len(data) < 2000:
        raise ValueError("the speech model returned almost nothing")
    return as_wav(data)


def write_whole(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    part = path.with_name(path.name + ".part")
    part.write_bytes(data)
    os.chmod(part, 0o644)
    os.replace(part, path)


def quota_day(now: datetime) -> str:
    """The speech model's daily allowance starts again at midnight on the US west coast."""
    return (now - timedelta(hours=8)).strftime("%Y-%m-%d")


def _day_memory(memory: dict, now: datetime) -> dict:
    day = quota_day(now)
    if memory.get("day") != day:
        keep = {key: memory[key] for key in ("seconds_per_character", "failed") if key in memory}
        memory.clear()
        memory.update({"day": day, "calls": {}, **keep})
    return memory.setdefault("calls", {})


def can_ask(memory: dict, voice: Voice, now: datetime) -> bool:
    """False when the speech model's allowance for today is spent or it has just refused."""
    calls = _day_memory(memory, now)
    blocked_until = memory.get("blocked_until", "")
    return not (blocked_until and blocked_until > now.isoformat()) and int(calls.get(voice.id, 0)) < voice.max_per_day


GIVE_UP_AFTER = 3
LOADED = "after loading its model"
FAILED_REMEMBERED = 2000


def worth_trying(jobs: list[Job], memory: dict) -> list[Job]:
    """Without the files the engine has failed at several times; a changed text has a new name."""
    failed = memory.get("failed", {})
    return [job for job in jobs if int(failed.get(job.path.name, 0)) < GIVE_UP_AFTER]


def waiting(jobs: list[Job], memory: dict, now: datetime) -> int:
    """How many of these files could still be made today."""
    return sum(1 for job in worth_trying(jobs, memory) if not job.voice.api or can_ask(memory, job.voice, now))


def make(settings: Settings, jobs: list[Job], memory: dict, now: datetime, clock=time.monotonic, run=subprocess.run,
         fetch=urllib.request.urlopen, budget: float | None = None) -> dict:
    """Makes as many of the missing files as the time for one run allows. `memory` keeps the
    speech model's count for the day and is changed in place."""
    started = clock()
    budget = settings.speech_time_budget_seconds if budget is None else budget
    report: dict = {"made": 0, "left": 0, "errors": []}
    calls = _day_memory(memory, now)
    asked_at: list[float] = [float(t) for t in memory.get("asked_at", [])]
    for job in [job for job in jobs if job.voice.api == "gemini"]:
        if not can_ask(memory, job.voice, now):
            continue  # today's allowance is spent: the other voices speak this alert
        moment = now.timestamp() + (clock() - started)
        asked_at = [t for t in asked_at if moment - t < 65]
        if len(asked_at) >= 2 or clock() - started > budget:
            report["left"] += 1  # the free allowance is three requests a minute: this one waits for a later run
            continue
        asked_at.append(moment)
        calls[job.voice.id] = int(calls.get(job.voice.id, 0)) + 1
        try:
            write_whole(job.path, ask_gemini(settings, job.voice, job.text, fetch))
            report["made"] += 1
        except urllib.error.HTTPError as exc:
            report["errors"].append(f"{job.voice.id}: HTTP {exc.code}")
            if exc.code == 429:  # the allowance is spent earlier than counted: stop asking for a while
                memory["blocked_until"] = (now + timedelta(hours=3)).isoformat()
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError, KeyError, IndexError) as exc:
            report["errors"].append(f"{job.voice.id}: {type(exc).__name__}: {exc}"[:160])
    memory["asked_at"] = asked_at
    groups: dict[tuple[str, ...], list[Job]] = {}
    for job in jobs:
        if not job.voice.api:
            groups.setdefault(tuple(job.voice.command), []).append(job)
    for group in groups.values():
        remaining = budget - (clock() - started)
        if remaining < 15:
            report["left"] += len(group)
            continue
        everything = len(group)
        # Only as much text as fits the time: a briefing is a hundred times longer than a headline.
        rate = min(1.0, max(0.01, float(memory.get("seconds_per_character", 0.12))))
        room, taken = min(remaining * 0.6, settings.speech_slice_seconds) / rate, []
        for job in group[:settings.speech_max_files_per_run]:
            if taken and room < len(job.text):
                break
            taken.append(job)
            room -= len(job.text)
        group = taken
        folders = {job.path.parent for job in group}
        for folder in folders:
            folder.mkdir(parents=True, exist_ok=True)
        began = clock()
        error = run_command(group, remaining, run)
        if error:
            report["errors"].append(f"{group[0].voice.id}: {error}")
        failed = memory.setdefault("failed", {})
        characters = 0
        done = [job for job in group if job.path.is_file() and job.path.stat().st_size >= 1000]
        down = engine_down(error, len(done))
        for job in group:
            if job in done:
                report["made"] += 1
                characters += len(job.text)
                failed.pop(job.path.name, None)
            else:
                job.path.unlink(missing_ok=True)
                report["left"] += 1
                if not down:  # the engine worked and had its chance at this one
                    failed[job.path.name] = int(failed.get(job.path.name, 0)) + 1
        for name in list(failed)[:-FAILED_REMEMBERED]:  # the oldest go: their texts are long gone
            del failed[name]
        if characters and clock() - began > 1:
            memory["seconds_per_character"] = round((clock() - began) / characters, 4)
        for folder in folders:
            for stray in folder.glob("*.part*"):
                stray.unlink(missing_ok=True)
        report["left"] += everything - len(group)
    report["seconds"] = round(clock() - started, 1)
    report["speech_model_calls_today"] = dict(calls)
    return report
