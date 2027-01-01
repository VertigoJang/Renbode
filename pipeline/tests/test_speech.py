# SPDX-License-Identifier: AGPL-3.0-only
import os as _os

_os.environ["RENBODE_SOCIAL_FILE"] = _os.devnull  # the tests read no Bluesky account unless they name a list

import base64
import io
import json
import os
import stat
import tempfile
import time
import unittest
import urllib.error
import wave
from datetime import datetime, timedelta, timezone
from pathlib import Path

from renbode_pipeline import speech
from renbode_pipeline.config import Settings
from renbode_pipeline.run import State, stage_news, stage_speech

FIXTURES = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 12, 30, 12, 0, tzinfo=timezone.utc)
GOOGLE = "https://generativelanguage.googleapis.com/v1beta/openai"

ENGINE = '''#!/usr/bin/env python3
import json, os, sys
doc = json.load(sys.stdin)
log = os.environ.get("FAKE_LOG")
if log:
    with open(log, "a") as out:
        out.write(json.dumps({"jobs": [[j["voice"], j["lang"]] for j in doc["jobs"]],
                              "key_seen": any(k.startswith("RENBODE_LLM") for k in os.environ),
                              "threads": os.environ.get("OMP_NUM_THREADS"), "extra": os.environ.get("EXTRA")}) + "\\n")
for job in doc["jobs"]:
    if job["lang"] == os.environ.get("FAKE_FAIL"):
        continue
    with open(job["out"], "wb") as out:
        out.write((job["voice"] + "|" + job["lang"] + "|" + job["text"]).encode() + b"." * 2000)
'''


def alert(story, minutes_ago, title="Explosions reported near the port", ko="항구 인근에서 폭발 보고", outlets=4, **more):
    titles = {"ko": ko} if ko else {}
    return {"story_id": story, "title": title, "titles": {**titles, **more}, "time": (NOW - timedelta(minutes=minutes_ago)).isoformat(),
            "credibility": 80, "countries": ["YE"], "outlets": outlets}


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.out = self.root / "data"
        self.out.mkdir()
        self.engine = self.root / "engine"
        self.engine.write_text(ENGINE)
        self.engine.chmod(self.engine.stat().st_mode | stat.S_IXUSR)
        self.log = self.root / "engine.log"
        os.environ["FAKE_LOG"] = str(self.log)
        self.addCleanup(os.environ.pop, "FAKE_LOG", None)
        self.addCleanup(os.environ.pop, "FAKE_FAIL", None)
        self.config = self.root / "tts.json"
        self.write_config()

    def write_config(self, gemini=True, languages=("ko", "en", "de")):
        voices = [
            {"id": "f1", "command": [str(self.engine)], "style": "F1", "languages": list(languages), "env": {"EXTRA": "yes"}},
            {"id": "m1", "command": [str(self.engine)], "style": "M1", "languages": list(languages)},
        ]
        if gemini:
            voices.append({"id": "gemini", "api": "gemini", "model": "speech-model", "speaker": "Kore", "languages": ["ko"], "max_per_day": 3})
        self.config.write_text(json.dumps({"voices": voices}))

    def settings(self, **more):
        # The greeting has its own test; the counts below are about alerts and test sentences.
        base = {"out_dir": self.out, "tts_file": self.config, "llm_base_url": GOOGLE, "llm_api_key": "secret-key", "llm_model": "m", "speech_welcome": False}
        return Settings(**{**base, **more})

    def voices(self, settings=None):
        settings = settings or self.settings()
        return speech.usable(speech.load_voices(self.config), settings)

    def engine_calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()] if self.log.exists() else []


def spoken_reply(data=None):
    """What the speech model answers: a WAV file inside JSON."""
    if data is None:
        raw = io.BytesIO()
        with wave.open(raw, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(24000)
            handle.writeframes(b"\x01\x02" * 4000)
        data = raw.getvalue()

    class Reply(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    body = {"candidates": [{"content": {"parts": [{"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(data).decode()}}]}}]}
    return Reply(json.dumps(body).encode())


class TextTests(Case):
    def test_what_is_said(self):
        one = alert("a", 5)
        self.assertEqual(speech.alert_text(one, "ko"), "속보. 항구 인근에서 폭발 보고. 4개 언론사 보도.")
        self.assertEqual(speech.alert_text(one, "en"), "Breaking. Explosions reported near the port. Reported by 4 outlets.")
        self.assertIsNone(speech.alert_text(one, "de"))  # no German headline yet: nothing is made for German
        self.assertEqual(speech.alert_text(alert("b", 5, outlets=1), "ko"), "속보. 항구 인근에서 폭발 보고.")
        self.assertEqual(speech.alert_text(alert("c", 5, title="Is this the end?"), "en"), "Breaking. Is this the end? Reported by 4 outlets.")
        self.assertEqual(speech.alert_text(alert("d", 5, ja="港の近くで爆発"), "ja"), "速報。 港の近くで爆発。 4社が報道。")

    def test_a_changed_headline_gets_another_file(self):
        voice = self.voices()[0]
        self.assertNotEqual(speech.file_stem(voice, "ko", "속보. 가."), speech.file_stem(voice, "ko", "속보. 나."))
        self.assertTrue(speech.file_stem(voice, "ko", "속보. 가.").endswith(".f1.ko"))


class ConfigTests(Case):
    def test_only_entries_that_make_sense(self):
        self.config.write_text(json.dumps({"voices": [
            {"id": "f1", "command": [str(self.engine)], "languages": ["ko", "xx", "en"]},
            {"id": "F 1", "command": [str(self.engine)], "languages": ["ko"]},
            {"id": "f1", "command": [str(self.engine)], "languages": ["de"]},
            {"id": "none", "languages": ["ko"]},
            {"id": "other", "api": "somebody", "languages": ["ko"]},
            {"id": "empty", "command": [str(self.engine)], "languages": ["xx"]},
            {"id": "g", "api": "gemini", "model": "speech-model", "languages": ["ko"], "max_per_day": "many"},
        ]}))
        voices = speech.load_voices(self.config)
        self.assertEqual([(v.id, v.languages) for v in voices], [("f1", ["ko", "en"]), ("g", ["ko"])])
        self.assertEqual(voices[1].max_per_day, 10)
        self.assertEqual(speech.load_voices(self.root / "missing.json"), [])

    def test_which_voices_can_work_here(self):
        self.assertEqual([v.id for v in self.voices()], ["f1", "m1", "gemini"])
        # A key of another provider is never sent to Google, and without a key there is no such voice.
        self.assertEqual([v.id for v in self.voices(self.settings(llm_base_url="https://openrouter.ai/api/v1"))], ["f1", "m1"])
        self.assertEqual([v.id for v in self.voices(self.settings(llm_api_key=""))], ["f1", "m1"])
        self.engine.unlink()
        self.assertEqual([v.id for v in self.voices()], ["gemini"])

    def test_the_repository_names_no_engine(self):
        from renbode_pipeline.config import DATA_DIR

        self.assertEqual(speech.load_voices(DATA_DIR / "tts.json"), [])


class AttachTests(Case):
    def test_order_and_what_exists(self):
        alerts = [alert("old", 60, title="Talks collapse", ko="회담 결렬"), alert("new", 2, de="Explosionen nahe dem Hafen")]
        jobs = speech.attach(self.out, alerts, self.voices())
        order = [(job.alert["story_id"], job.lang, job.voice.id) for job in jobs]
        # The newest alert first; in it Korean in every voice, then English, then German.
        self.assertEqual(order[:7], [("new", "ko", "f1"), ("new", "ko", "m1"), ("new", "ko", "gemini"),
                                     ("new", "en", "f1"), ("new", "en", "m1"), ("new", "de", "f1"), ("new", "de", "m1")])
        self.assertEqual(order[7:], [("old", "ko", "f1"), ("old", "ko", "m1"), ("old", "ko", "gemini"), ("old", "en", "f1"), ("old", "en", "m1")])
        self.assertNotIn("audio", alerts[0])
        jobs[0].path.parent.mkdir(parents=True)
        jobs[0].path.write_bytes(b"x" * 2000)
        left = speech.attach(self.out, alerts, self.voices())
        self.assertEqual(len(left), len(jobs) - 1)
        self.assertEqual(alerts[1]["audio"], {"f1": {"ko": f"audio/alerts/{jobs[0].path.name}"}})
        self.assertTrue(jobs[0].path.name.endswith(".f1.ko.mp3"))
        self.assertTrue(jobs[2].path.name.endswith(".gemini.ko.wav"))

    def test_two_alerts_with_the_same_words_share_one_file(self):
        jobs = speech.attach(self.out, [alert("a", 5), alert("b", 9)], self.voices())
        self.assertEqual(len(jobs), 5)


class MakeTests(Case):
    def test_local_engine_makes_all_voices_in_one_go_and_gets_no_key(self):
        os.environ["RENBODE_LLM_API_KEY"] = "secret-key"
        self.addCleanup(os.environ.pop, "RENBODE_LLM_API_KEY", None)
        self.write_config(gemini=False)
        alerts = [alert("a", 2)]
        jobs = speech.attach(self.out, alerts, self.voices())
        report = speech.make(self.settings(), jobs, {}, NOW)
        self.assertEqual((report["made"], report["left"], report["errors"]), (4, 0, []))
        calls = self.engine_calls()
        self.assertEqual(len(calls), 1)  # one process: a model would be loaded once
        self.assertEqual(calls[0]["jobs"], [["F1", "ko"], ["M1", "ko"], ["F1", "en"], ["M1", "en"]])
        self.assertFalse(calls[0]["key_seen"])
        self.assertEqual((calls[0]["threads"], calls[0]["extra"]), ("1", "yes"))
        self.assertEqual(speech.attach(self.out, alerts, self.voices()), [])
        self.assertEqual(sorted(alerts[0]["audio"]), ["f1", "m1"])

    def test_a_file_the_engine_did_not_write_is_left_for_later(self):
        self.write_config(gemini=False)
        os.environ["FAKE_FAIL"] = "en"
        jobs = speech.attach(self.out, [alert("a", 2)], self.voices())
        report = speech.make(self.settings(), jobs, {}, NOW)
        self.assertEqual((report["made"], report["left"]), (2, 2))

    def test_out_of_time_leaves_the_rest(self):
        self.write_config(gemini=False)
        jobs = speech.attach(self.out, [alert("a", 2)], self.voices())
        ticks = iter([0.0, 10_000.0, 10_000.0, 10_000.0])
        report = speech.make(self.settings(), jobs, {}, NOW, clock=lambda: next(ticks, 10_000.0))
        self.assertEqual(speech.make(self.settings(), jobs, {}, NOW, budget=3)["made"], 0)  # too little time to start an engine
        self.assertEqual((report["made"], report["left"]), (0, 4))
        self.assertEqual(self.engine_calls(), [])

    def test_an_engine_that_breaks_is_reported(self):
        self.write_config(gemini=False)
        self.engine.write_text("#!/bin/sh\necho 'model not found' >&2\nexit 3\n")
        jobs = speech.attach(self.out, [alert("a", 2)], self.voices())
        report = speech.make(self.settings(), jobs, {}, NOW)
        self.assertEqual(report["made"], 0)
        self.assertIn("model not found", report["errors"][0])

    def test_a_broken_engine_does_not_make_the_waiting_files_hopeless(self):
        self.write_config(gemini=False)
        working = self.engine.read_text()
        self.engine.write_text("#!/bin/sh\necho 'model not found' >&2\nexit 3\n")
        alerts, memory = [alert("a", 2)], {}
        for _ in range(speech.GIVE_UP_AFTER + 1):  # the model cannot be loaded for a while
            jobs = speech.worth_trying(speech.attach(self.out, alerts, self.voices()), memory)
            self.assertEqual(len(jobs), 4)
            speech.make(self.settings(), jobs, memory, NOW)
        self.assertEqual(memory.get("failed"), {})
        self.engine.write_text(working)  # repaired: everything is made
        jobs = speech.worth_trying(speech.attach(self.out, alerts, self.voices()), memory)
        self.assertEqual(speech.make(self.settings(), jobs, memory, NOW)["made"], 4)

    def test_an_engine_that_loads_and_then_fails_at_the_only_file_gives_it_up(self):
        self.write_config(gemini=False, languages=("ko",))
        self.engine.write_text("#!/bin/sh\ncat >/dev/null\necho 'model ready in 1.0s' >&2\necho 'F1 ko failed: ValueError' >&2\nexit 1\n")
        alerts, memory = [alert("a", 2)], {}
        for _ in range(speech.GIVE_UP_AFTER):
            jobs = speech.worth_trying(speech.attach(self.out, alerts, self.voices()), memory)
            self.assertEqual(len(jobs), 2)
            report = speech.make(self.settings(), jobs, memory, NOW)
            self.assertIn(speech.LOADED, report["errors"][0])
        self.assertEqual(speech.worth_trying(speech.attach(self.out, alerts, self.voices()), memory), [])

    def test_a_file_a_working_engine_cannot_make_is_given_up_after_three_tries(self):
        self.write_config(gemini=False)
        os.environ["FAKE_FAIL"] = "en"
        alerts, memory = [alert("a", 2)], {}
        for attempt in range(speech.GIVE_UP_AFTER):
            jobs = speech.worth_trying(speech.attach(self.out, alerts, self.voices()), memory)
            self.assertEqual(len(jobs), 4 if attempt == 0 else 2)
            speech.make(self.settings(), jobs, memory, NOW)
        self.assertEqual(speech.worth_trying(speech.attach(self.out, alerts, self.voices()), memory), [])
        self.assertEqual(sorted(set(memory["failed"].values())), [speech.GIVE_UP_AFTER])

    def gemini_jobs(self, count):
        alerts = [alert(f"s{n}", n + 1, ko=f"제목 {n}") for n in range(count)]
        return [job for job in speech.attach(self.out, alerts, self.voices()) if job.voice.api]

    def test_speech_model_is_asked_with_the_text_alone(self):
        seen = []

        def fetch(request, timeout=0):
            seen.append((request.full_url, dict(request.header_items()), json.loads(request.data)))
            return spoken_reply()

        memory = {}
        report = speech.make(self.settings(), self.gemini_jobs(1), memory, NOW, fetch=fetch)
        self.assertEqual((report["made"], report["errors"]), (1, []))
        url, headers, body = seen[0]
        self.assertEqual(url, "https://generativelanguage.googleapis.com/v1beta/models/speech-model:generateContent")
        self.assertEqual(headers["X-goog-api-key"], "secret-key")
        self.assertEqual(body["contents"][0]["parts"][0]["text"], "속보. 제목 0. 4개 언론사 보도.")
        self.assertEqual(body["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"], "Kore")
        self.assertEqual(memory["calls"], {"gemini": 1})
        files = list((self.out / "audio" / "alerts").iterdir())
        self.assertEqual(len(files), 1)
        with wave.open(str(files[0])) as handle:
            self.assertEqual(handle.getframerate(), 24000)

    def test_bare_samples_become_a_wav_file(self):
        report = speech.make(self.settings(), self.gemini_jobs(1), {}, NOW, fetch=lambda r, timeout=0: spoken_reply(b"\x00\x01" * 3000))
        self.assertEqual(report["made"], 1)
        with wave.open(str(next((self.out / "audio" / "alerts").iterdir()))) as handle:
            self.assertEqual((handle.getnchannels(), handle.getsampwidth(), handle.getnframes()), (1, 2, 3000))

    def test_daily_allowance_and_pace(self):
        asked = []

        def fetch(request, timeout=0):
            asked.append(1)
            return spoken_reply()

        memory = {}
        jobs = self.gemini_jobs(5)
        first = speech.make(self.settings(), jobs, memory, NOW, fetch=fetch)
        self.assertEqual((first["made"], first["left"], len(asked)), (2, 3, 2))  # two within a minute, the rest waits
        at_once = speech.make(self.settings(), jobs[2:], memory, NOW + timedelta(seconds=20), fetch=fetch)
        self.assertEqual((at_once["made"], at_once["left"], len(asked)), (0, 3, 2))  # a run right after asks nothing
        second = speech.make(self.settings(), jobs[2:], memory, NOW + timedelta(minutes=3), fetch=fetch)
        self.assertEqual((second["made"], second["left"], len(asked)), (1, 0, 3))  # the day's three are spent; nothing is left to wait for
        self.assertEqual(speech.waiting(jobs[3:], memory, NOW + timedelta(minutes=3)), 0)
        third = speech.make(self.settings(), jobs[3:], memory, NOW + timedelta(minutes=6), fetch=fetch)
        self.assertEqual((third["made"], third["left"], len(asked)), (0, 0, 3))
        tomorrow = speech.make(self.settings(), jobs[3:], memory, NOW + timedelta(days=1), fetch=fetch)
        self.assertEqual(tomorrow["made"], 2)

    def test_refused_for_today_stops_asking(self):
        def refuse(request, timeout=0):
            raise urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", {}, io.BytesIO(b"{}"))

        memory = {}
        asked = []
        jobs = self.gemini_jobs(2)
        report = speech.make(self.settings(), jobs, memory, NOW, fetch=refuse)
        self.assertEqual((report["made"], report["left"], report["errors"]), (0, 0, ["gemini: HTTP 429"]))
        again = speech.make(self.settings(), jobs, memory, NOW + timedelta(hours=1), fetch=lambda r, timeout=0: asked.append(1))
        self.assertEqual((again["made"], asked), (0, []))
        later = speech.make(self.settings(), jobs[:1], memory, NOW + timedelta(hours=4), fetch=lambda r, timeout=0: spoken_reply())
        self.assertEqual(later["made"], 1)

    def test_no_answer_from_the_network_is_only_noted(self):
        def down(request, timeout=0):
            raise urllib.error.URLError("temporary failure in name resolution")

        report = speech.make(self.settings(), self.gemini_jobs(1), {}, NOW, fetch=down)
        self.assertEqual(report["made"], 0)
        self.assertIn("URLError", report["errors"][0])


class StageTests(Case):
    def write_alerts(self, alerts):
        (self.out / "alerts.json").write_text(json.dumps({"generated_at": NOW.isoformat(), "alerts": alerts}))

    def test_stage_makes_files_and_names_them(self):
        state_dir = self.root / "state"
        state_dir.mkdir()
        (state_dir / "speech.request").write_text("x")
        self.write_alerts([alert("a", 2), alert("b", 30, title="Talks collapse", ko="")])
        old = self.out / "audio" / "alerts" / "0000.f1.ko.mp3"
        old.parent.mkdir(parents=True)
        old.write_bytes(b"x" * 2000)
        os.utime(old, (time.time() - 3600, time.time() - 3600))
        gone = self.out / "audio" / "test" / "0000.x9.ko.mp3"  # the sentence of a voice that is no longer offered
        gone.parent.mkdir(parents=True)
        gone.write_bytes(b"x" * 2000)
        os.utime(gone, (time.time() - 3600, time.time() - 3600))
        report = stage_speech(self.settings(), None, NOW, State(state_dir), fetch=lambda r, timeout=0: spoken_reply())
        # alerts: a ko x3, en x2; b en x2 (b has no Korean headline yet). Sentences for trying a voice: ko x3, en x2, de x2.
        self.assertEqual(report["made"], 14)
        self.assertEqual([call["jobs"] for call in self.engine_calls()],
                         [[["F1", "ko"], ["M1", "ko"], ["F1", "ko"], ["M1", "ko"]],  # Korean first: the alert, then the test sentence
                          [["F1", "en"], ["M1", "en"], ["F1", "en"], ["M1", "en"], ["F1", "en"], ["M1", "en"], ["F1", "de"], ["M1", "de"]]])
        self.assertEqual(report["voices"], ["f1", "m1", "gemini"])
        self.assertEqual(report["removed"], 2)
        self.assertFalse(old.exists())
        self.assertFalse(gone.exists())
        self.assertFalse((state_dir / "speech.request").exists())
        doc = json.loads((self.out / "alerts.json").read_text())
        self.assertEqual([(v["id"], v["languages"], sorted(v["test"])) for v in doc["voices"]],
                         [("f1", ["ko", "en", "de"], ["de", "en", "ko"]), ("m1", ["ko", "en", "de"], ["de", "en", "ko"]), ("gemini", ["ko"], ["ko"])])
        for voice in doc["voices"]:
            for path in voice["test"].values():
                self.assertRegex(path, r"^audio/test/[0-9a-f]{16}\.[a-z0-9]+\.[a-z]{2}\.(mp3|wav)$")
                self.assertTrue((self.out / path).is_file(), path)
        self.assertIn("음성 시험", (self.out / doc["voices"][0]["test"]["ko"]).read_bytes().decode("utf-8", "replace"))
        first = doc["alerts"][0]["audio"]
        self.assertEqual(sorted(first), ["f1", "gemini", "m1"])
        self.assertEqual(sorted(first["f1"]), ["en", "ko"])
        for by_lang in first.values():
            for path in by_lang.values():
                self.assertTrue((self.out / path).is_file(), path)
        self.assertEqual(sorted(doc["alerts"][1]["audio"]["f1"]), ["en"])
        again = stage_speech(self.settings(), None, NOW, State(state_dir), fetch=lambda r, timeout=0: spoken_reply())
        self.assertEqual((again["made"], len(self.engine_calls())), (0, 2))

    def test_stage_without_voices_does_nothing(self):
        self.config.write_text(json.dumps({"voices": []}))
        state_dir = self.root / "state"
        state_dir.mkdir()
        (state_dir / "speech.request").write_text("x")
        self.write_alerts([alert("a", 2)])
        report = stage_speech(self.settings(), None, NOW, State(state_dir))
        self.assertEqual((report["made"], report["voices"]), (0, []))
        self.assertFalse((state_dir / "speech.request").exists())
        self.assertNotIn("audio", json.loads((self.out / "alerts.json").read_text())["alerts"][0])

    def test_request_stays_only_when_a_run_got_somewhere_and_more_is_left(self):
        state_dir = self.root / "state"
        state_dir.mkdir()
        self.write_config(gemini=False)
        os.environ["FAKE_FAIL"] = "en"
        (state_dir / "speech.request").write_text("x")
        self.write_alerts([alert("a", 2)])
        report = stage_speech(self.settings(), None, NOW, State(state_dir))
        self.assertEqual((report["made"], report["left"]), (6, 4))  # made: the alert and the test sentence in ko, the sentence in de
        self.assertTrue((state_dir / "speech.request").exists())
        report = stage_speech(self.settings(), None, NOW, State(state_dir))  # nothing new this time: stop asking
        self.assertEqual(report["made"], 0)
        self.assertFalse((state_dir / "speech.request").exists())

    def test_every_voice_gets_a_greeting_that_is_listed_and_kept(self):
        state_dir = self.root / "state"
        state_dir.mkdir()
        self.write_config(gemini=False, languages=("ko", "en"))
        self.write_alerts([])
        jobs = speech.test_jobs(self.out, self.voices())
        self.assertEqual([(job.voice.id, job.lang, job.text == speech.WELCOME_TEXT[job.lang]) for job in jobs],
                         [("f1", "ko", False), ("f1", "ko", True), ("m1", "ko", False), ("m1", "ko", True),
                          ("f1", "en", False), ("f1", "en", True), ("m1", "en", False), ("m1", "en", True)])
        self.assertIn("렌보더", speech.WELCOME_TEXT["ko"])
        self.assertEqual(set(speech.WELCOME_TEXT), set(speech.TEST_TEXT))               # a greeting in every language of the app
        settings = self.settings(speech_welcome=True)
        report = stage_speech(settings, None, NOW, State(state_dir))
        self.assertEqual((report["made"], report["left"]), (8, 0))
        doc = json.loads((self.out / "alerts.json").read_text())
        for voice in doc["voices"]:
            self.assertEqual(sorted(voice["welcome"]), ["en", "ko"])
            for path in voice["welcome"].values():
                self.assertRegex(path, r"^audio/test/[A-Za-z0-9][A-Za-z0-9._-]{0,80}\.(mp3|wav)$")   # a path the terminal program accepts
                self.assertTrue((self.out / path).is_file())
            self.assertNotEqual(voice["welcome"]["ko"], voice["test"]["ko"])
        # A later run makes nothing again and removes none of them.
        again = stage_speech(settings, None, NOW, State(state_dir))
        self.assertEqual((again["made"], again["removed"]), (0, 0))

    def test_a_voice_can_be_tried_when_there_is_no_alert(self):
        state_dir = self.root / "state"
        state_dir.mkdir()
        self.write_config(gemini=False, languages=("ko", "en"))
        self.write_alerts([])
        self.assertEqual([(job.voice.id, job.lang) for job in speech.test_jobs(self.out, self.voices(), False)],
                         [("f1", "ko"), ("m1", "ko"), ("f1", "en"), ("m1", "en")])
        report = stage_speech(self.settings(), None, NOW, State(state_dir))
        self.assertEqual((report["made"], report["left"]), (4, 0))
        doc = json.loads((self.out / "alerts.json").read_text())
        self.assertEqual(sorted(doc["voices"][1]["test"]), ["en", "ko"])
        self.assertEqual(speech.test_jobs(self.out, self.voices(), False), [])
        self.assertEqual(stage_speech(self.settings(), None, NOW, State(state_dir))["made"], 0)

    def test_news_stage_asks_for_the_test_sentences_too(self):
        state_dir = self.root / "state"
        now = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
        self.write_config(gemini=False, languages=("ko",))
        stage_news(self.settings(llm_api_key=""), FIXTURES, now, State(state_dir))
        self.assertTrue((state_dir / "speech.request").exists())
        stage_speech(self.settings(llm_api_key=""), None, now, State(state_dir))
        stage_news(self.settings(llm_api_key=""), FIXTURES, now, State(state_dir))
        doc = json.loads((self.out / "alerts.json").read_text())
        self.assertEqual([sorted(v.get("test", {})) for v in doc["voices"]], [["ko"], ["ko"]])  # the news stage keeps naming them

    def test_news_stage_lists_voices_and_asks_for_speech(self):
        state_dir = self.root / "state"
        now = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
        self.write_config(gemini=False)
        report = stage_news(self.settings(llm_api_key=""), FIXTURES, now, State(state_dir))
        doc = json.loads((self.out / "alerts.json").read_text())
        self.assertEqual([v["id"] for v in doc["voices"]], ["f1", "m1"])
        self.assertEqual(report["speech"]["voices"], ["f1", "m1"])
        if doc["alerts"]:
            self.assertGreater(report["speech"]["files_missing"], 0)
            self.assertTrue((state_dir / "speech.request").exists())
            made = stage_speech(self.settings(llm_api_key=""), None, now, State(state_dir))
            self.assertGreater(made["made"], 0)
            again = stage_news(self.settings(llm_api_key=""), FIXTURES, now, State(state_dir))
            self.assertEqual(again["speech"]["files_missing"], 0)  # the news stage keeps the names of files that exist
            self.assertIn("audio", json.loads((self.out / "alerts.json").read_text())["alerts"][0])


def story(ident, title, ko, minutes_ago=5, priority="medium", outlets=1, reports=1, **more):
    return {"id": ident, "title": title, "titles": {**({"ko": ko} if ko else {}), **more}, "updated": (NOW - timedelta(minutes=minutes_ago)).isoformat(),
            "priority": priority, "report_count": reports, "sources": [{"id": f"s{n}", "name": f"S{n}"} for n in range(outlets)]}


def page(headline, text):
    return {"headline": headline, "sections": [{"title": "", "text": text, "story_ids": []}]}


class ListenTests(Case):
    """What is read when a listener presses "listen": the briefing and the reports' headlines."""

    def publish(self, stories, briefing=None):
        (self.out / "stories.json").write_text(json.dumps({"generated_at": NOW.isoformat(), "stories": stories}))
        if briefing is not None:
            (self.out / "briefing.json").write_text(json.dumps({"id": "20261230T1200Z", "texts": briefing, "audio": {}}))
        (self.out / "alerts.json").write_text(json.dumps({"generated_at": NOW.isoformat(), "alerts": []}))

    def listen(self):
        return json.loads((self.out / "listen.json").read_text())

    def test_what_a_report_says(self):
        self.assertEqual(speech.story_text(story("a", "Talks collapse", "회담 결렬", outlets=3), "ko"), "회담 결렬. 3개 언론사 보도.")
        self.assertEqual(speech.story_text(story("a", "Talks collapse", "회담 결렬"), "en"), "Talks collapse.")
        self.assertIsNone(speech.story_text(story("a", "Talks collapse", ""), "ko"))   # not translated yet: nothing to read

    def test_order_the_briefing_first_and_the_main_language_first(self):
        self.write_config(languages=("ko", "en"))
        self.publish([story("old", "Old", "오래된 소식", 90), story("big", "Big", "큰 소식", 60, reports=4), story("hot", "Hot", "급한 소식", 30, "high"),
                      story("new", "New", "", 1)],
                     {"ko": page("브리핑", "본문."), "en": page("Briefing", "Text.")})
        doc, jobs = speech.reading(self.out, self.voices(), speech.Listen())
        self.assertEqual(doc, {"briefing": {"id": "20261230T1200Z", "audio": {}}, "stories": {}})
        self.assertEqual({job.voice.id for job in jobs}, {"f1", "m1"})                 # the speech model keeps its allowance for alerts
        said = [(job.voice.id, job.lang, job.text.split(".")[0]) for job in jobs]
        self.assertEqual(said[:10], [("f1", "ko", "브리핑"), ("m1", "ko", "브리핑"), ("f1", "ko", "급한 소식"), ("m1", "ko", "급한 소식"),
                                     ("f1", "ko", "큰 소식"), ("m1", "ko", "큰 소식"), ("f1", "ko", "오래된 소식"), ("m1", "ko", "오래된 소식"),
                                     ("f1", "en", "Briefing"), ("m1", "en", "Briefing")])
        self.assertEqual([entry for entry in said if entry[1] == "en"][2:4], [("f1", "en", "Hot"), ("m1", "en", "Hot")])
        self.assertIn(("f1", "en", "New"), said)        # no Korean headline yet, but English can be read
        self.assertNotIn(("f1", "ko", ""), said)
        self.assertEqual(jobs[0].text, "브리핑. 본문.")
        self.assertTrue(all(str(job.path).startswith(str(self.out / "audio" / "read")) for job in jobs))

    def test_the_settings_narrow_it(self):
        self.write_config(gemini=False, languages=("ko", "en", "de"))
        self.publish([story(f"s{n}", f"Story {n}", f"소식 {n}", n) for n in range(5)], {"ko": page("브리핑", "본문."), "en": page("Briefing", "Text.")})
        config = json.loads(self.config.read_text())
        config["listen"] = {"stories": False}
        self.config.write_text(json.dumps(config))
        self.assertEqual(len(speech.reading(self.out, self.voices(), speech.load_listen(self.config))[1]), 4)   # the briefing: 2 voices x ko, en
        config["listen"] = {"briefing": False, "languages": ["ko", "zz"], "max_stories": 2}
        self.config.write_text(json.dumps(config))
        jobs = speech.reading(self.out, self.voices(), speech.load_listen(self.config))[1]
        self.assertEqual([(job.voice.id, job.lang, job.text) for job in jobs],
                         [("f1", "ko", "소식 0."), ("m1", "ko", "소식 0."), ("f1", "ko", "소식 1."), ("m1", "ko", "소식 1.")])
        self.assertEqual(speech.load_listen(self.root / "missing.json"), speech.Listen())
        # The briefing in two languages only, the reports in every language of the voices.
        config["listen"] = {"briefing": ["ko", "en"], "stories": True, "max_stories": 1}
        self.config.write_text(json.dumps(config))
        self.publish([story("a", "Talks collapse", "회담 결렬", de="Gespräche gescheitert")],
                     {"ko": page("브리핑", "본문."), "en": page("Briefing", "Text."), "de": page("Lagebericht", "Text.")})
        jobs = speech.reading(self.out, self.voices(), speech.load_listen(self.config))[1]
        self.assertEqual(sorted({job.lang for job in jobs if job.text.startswith(("브리핑", "Briefing", "Lagebericht"))}), ["en", "ko"])
        self.assertEqual(sorted({job.lang for job in jobs if not job.text.startswith(("브리핑", "Briefing", "Lagebericht"))}), ["de", "en", "ko"])
        config["listen"] = {"briefing": ["ko"], "stories": ["en"], "languages": ["ko"]}
        self.config.write_text(json.dumps(config))
        self.assertEqual([(job.lang, job.text) for job in speech.reading(self.out, self.voices(), speech.load_listen(self.config))[1]],
                         [("ko", "브리핑. 본문."), ("ko", "브리핑. 본문.")])   # `languages` narrows both: no report is left

    def test_stage_reads_them_and_lists_them(self):
        state_dir = self.root / "state"
        state_dir.mkdir()
        self.write_config(gemini=False, languages=("ko", "en"))
        self.publish([story("a", "Talks collapse", "회담 결렬", outlets=2), story("b", "Strike reported", "")], {"ko": page("브리핑", "본문."), "en": page("Briefing", "Text.")})
        gone = self.out / "audio" / "read" / "0000.f1.ko.mp3"   # a report that is no longer published
        gone.parent.mkdir(parents=True)
        gone.write_bytes(b"x" * 2000)
        os.utime(gone, (time.time() - 3600, time.time() - 3600))
        report = stage_speech(self.settings(), None, NOW, State(state_dir))
        # test sentences 4, briefing 4, report a 4 (ko, en), report b 2 (en only)
        self.assertEqual((report["made"], report["left"], report["removed"]), (14, 0, 1))
        self.assertFalse(gone.exists())
        doc = self.listen()
        self.assertEqual(doc["briefing"]["id"], "20261230T1200Z")
        self.assertEqual({voice: sorted(by) for voice, by in doc["briefing"]["audio"].items()}, {"f1": ["en", "ko"], "m1": ["en", "ko"]})
        self.assertEqual({ident: {voice: sorted(by) for voice, by in found.items()} for ident, found in doc["stories"].items()},
                         {"a": {"f1": ["en", "ko"], "m1": ["en", "ko"]}, "b": {"f1": ["en"], "m1": ["en"]}})
        path = doc["stories"]["a"]["m1"]["ko"]
        self.assertRegex(path, r"^audio/read/[0-9a-f]{16}\.m1\.ko\.mp3$")
        self.assertIn("회담 결렬. 2개 언론사 보도.", (self.out / path).read_bytes().decode("utf-8", "replace"))
        self.assertIn("브리핑. 본문.", (self.out / doc["briefing"]["audio"]["f1"]["ko"]).read_bytes().decode("utf-8", "replace"))
        self.assertEqual(stage_speech(self.settings(), None, NOW, State(state_dir))["made"], 0)   # nothing twice
        # A new briefing: the old reading goes, the new one is made.
        self.publish([story("a", "Talks collapse", "회담 결렬", outlets=2)], {"ko": page("새 브리핑", "새 본문.")})
        for file in (self.out / "audio" / "read").iterdir():
            os.utime(file, (time.time() - 3600, time.time() - 3600))
        report = stage_speech(self.settings(), None, NOW, State(state_dir))
        self.assertEqual((report["made"], report["removed"]), (2, 6))   # made: the new briefing in ko; removed: the old briefing 4, report b 2
        self.assertEqual(sorted(self.listen()["stories"]), ["a"])

    def test_a_file_the_engine_cannot_make_is_given_up(self):
        state_dir = self.root / "state"
        state_dir.mkdir()
        self.write_config(gemini=False, languages=("ko", "en"))
        self.publish([story("a", "Talks collapse", "회담 결렬")])
        os.environ["FAKE_FAIL"] = "en"
        made = [stage_speech(self.settings(), None, NOW, State(state_dir)) for _ in range(5)]
        self.assertEqual([run["made"] for run in made], [4, 0, 0, 0, 0])
        self.assertEqual([run["left"] for run in made][-2:], [0, 0])            # after three tries they no longer count as waiting
        self.assertEqual(len(self.engine_calls()), 2 + 2)                       # run 1: ko, then en; runs 2 and 3: en again; then never
        again = stage_news(self.settings(llm_api_key=""), FIXTURES, datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc), State(state_dir))
        self.assertIn("readings_missing", again["speech"])

    def test_a_long_text_takes_a_run_for_itself(self):
        self.write_config(gemini=False, languages=("ko",))
        long = "가" * 3000
        self.publish([story("a", "Talks collapse", "회담 결렬")], {"ko": page("브리핑", long)})
        jobs = speech.reading(self.out, self.voices(), speech.Listen())[1]
        memory = {"seconds_per_character": 0.1}
        ticks = iter(range(0, 100000, 20))   # every look at the clock is 20 s later
        report = speech.make(self.settings(), jobs, memory, NOW, clock=lambda: next(ticks), budget=420)
        self.assertEqual((report["made"], report["left"]), (1, 3))      # the briefing in one voice; the rest waits for the next run
        self.assertEqual(self.engine_calls()[0]["jobs"], [["F1", "ko"]])
        self.assertGreater(memory["seconds_per_character"], 0)          # how fast this machine is, for the next run

    def test_briefing_stage_asks_for_its_reading(self):
        from renbode_pipeline.run import stage_briefing
        state_dir = self.root / "state"
        now = datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc)
        self.write_config(gemini=False, languages=("ko", "en"))
        def speak_all():
            runs = []
            while (state_dir / "speech.request").exists() and len(runs) < 30:   # one run takes a slice of the work; the request stays while more is left
                runs.append(stage_speech(self.settings(llm_api_key=""), None, now, State(state_dir)))
            return runs

        stage_news(self.settings(llm_api_key=""), FIXTURES, now, State(state_dir))
        self.assertGreater(len(speak_all()), 1)
        self.assertFalse((state_dir / "speech.request").exists())
        stage_briefing(self.settings(llm_api_key=""), FIXTURES, now, State(state_dir))
        self.assertTrue((state_dir / "speech.request").exists())
        runs = speak_all()
        self.assertGreater(sum(run["made"] for run in runs), 0)
        self.assertEqual(runs[-1]["left"], 0)
        self.assertEqual({voice: sorted(by) for voice, by in self.listen()["briefing"]["audio"].items()}, {"f1": ["en"], "m1": ["en"]})  # without the AI the briefing exists in English only

    def test_a_server_without_voices_lists_nothing(self):
        self.config.write_text(json.dumps({"voices": []}))
        stage_news(self.settings(llm_api_key=""), FIXTURES, datetime(2026, 12, 29, 9, 0, tzinfo=timezone.utc), State(self.root / "state"))
        self.assertEqual({key: value for key, value in self.listen().items() if key != "generated_at"}, {"briefing": None, "stories": {}})
        self.assertFalse((self.root / "state" / "speech.request").exists())


if __name__ == "__main__":
    unittest.main()
