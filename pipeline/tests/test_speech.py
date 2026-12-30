# SPDX-License-Identifier: AGPL-3.0-only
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
        base = {"out_dir": self.out, "tts_file": self.config, "llm_base_url": GOOGLE, "llm_api_key": "secret-key", "llm_model": "m"}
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

    def test_a_voice_can_be_tried_when_there_is_no_alert(self):
        state_dir = self.root / "state"
        state_dir.mkdir()
        self.write_config(gemini=False, languages=("ko", "en"))
        self.write_alerts([])
        self.assertEqual([(job.voice.id, job.lang) for job in speech.test_jobs(self.out, self.voices())],
                         [("f1", "ko"), ("m1", "ko"), ("f1", "en"), ("m1", "en")])
        report = stage_speech(self.settings(), None, NOW, State(state_dir))
        self.assertEqual((report["made"], report["left"]), (4, 0))
        doc = json.loads((self.out / "alerts.json").read_text())
        self.assertEqual(sorted(doc["voices"][1]["test"]), ["en", "ko"])
        self.assertEqual(speech.test_jobs(self.out, self.voices()), [])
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


if __name__ == "__main__":
    unittest.main()
