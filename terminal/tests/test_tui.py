# SPDX-License-Identifier: AGPL-3.0-only
"""Tests of the terminal version that need neither a terminal nor the network."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "terminal"))
import renbode_tui as tui  # noqa: E402

PROGRAM = str(ROOT / "terminal" / "renbode_tui.py")


def sample_folder(tmp: str) -> None:
    now = datetime.now(timezone.utc).isoformat()
    data = Path(tmp) / "data"
    data.mkdir()
    story = {"id": "s1", "title": "Strike reported near the border", "titles": {"ko": "국경 인근 공습 보도"}, "updated": now, "published": now,
             "countries": ["SD"], "sources": [{"id": "a", "name": "Example News", "type": "wire", "url": "https://example.org/1"}],
             "report_count": 3, "reports": [], "credibility": {"score": 70, "level": "medium", "factors": {}}, "priority": "high"}
    (data / "stories.json").write_text(json.dumps({"generated_at": now, "sources_total": 1, "sources_reached": 1, "stories": [story],
                                                    "countries": {"SD": {"lat": 15, "lon": 30, "n3": "729", "names": {"en": "Sudan", "ko": "수단"}}}}))
    (data / "alerts.json").write_text(json.dumps({"alerts": [{"story_id": "s1", "title": story["title"], "titles": story["titles"], "time": now,
                                                              "credibility": 70, "countries": ["SD"], "outlets": 3}]}))
    (data / "meta.json").write_text(json.dumps({"app": "Renbode"}))


def one_frame(tmp: str, size: str, lang: str = "ko") -> str:
    env = {"PATH": "/usr/bin:/bin", "XDG_CACHE_HOME": tmp, "XDG_CONFIG_HOME": tmp, "HOME": tmp}
    done = subprocess.run([sys.executable, PROGRAM, "--url", tmp, "--lang", lang, "--once", size], capture_output=True, text=True, env=env, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout


class TextTests(unittest.TestCase):
    def test_wide_characters_count_two_columns(self):
        self.assertEqual(tui.text_width("속보 A"), 6)
        self.assertEqual(tui.text_width("café"), 4)
        self.assertEqual(tui.clip("미국, 쿠바에 군사 공격", 10), "미국, 쿠…")
        self.assertEqual(tui.text_width(tui.pad("속보", 9)), 9)
        self.assertEqual(tui.pad("7", 3, right=True), "  7")

    def test_wrap_keeps_words_and_breaks_long_ones(self):
        lines = tui.wrap("수단 정부는 준군사조직이 국경을 넘어 공격했다고 밝혔다", 20)
        self.assertTrue(all(tui.text_width(line) <= 20 for line in lines))
        self.assertEqual(" ".join(lines), "수단 정부는 준군사조직이 국경을 넘어 공격했다고 밝혔다")
        long = tui.wrap("全球冲突新闻全球冲突新闻全球冲突新闻", 10)
        self.assertTrue(all(tui.text_width(line) <= 10 for line in long))
        self.assertEqual("".join(long), "全球冲突新闻全球冲突新闻全球冲突新闻")

    def test_every_language_has_every_word(self):
        for code in tui.LANGS:
            self.assertEqual(sorted(tui.TEXT[code]), sorted(tui.TEXT["en"]), code)
            for key in ("min", "hour", "day", "outlets", "more"):
                self.assertIn("{n}", tui.TEXT[code][key], f"{code}.{key}")


class GlobeTests(unittest.TestCase):
    def test_coast_data_unpacks(self):
        lines = tui.load_coast()
        self.assertGreater(len(lines), 200)
        self.assertGreater(sum(len(line) for line in lines), 7000)
        for x, y, z in lines[0][:5]:
            self.assertAlmostEqual(x * x + y * y + z * z, 1.0, delta=1e-9)

    def test_centre_projects_to_the_middle_and_far_side_is_hidden(self):
        globe = tui.Globe()
        globe.lon, globe.lat = 127.0, 37.5
        col, row = globe.project(127.0, 37.5, 80, 40)
        self.assertAlmostEqual(col, 40, delta=0.01)
        self.assertAlmostEqual(row, 20, delta=0.01)
        self.assertIsNone(globe.project(-53.0, -37.5, 80, 40))
        self.assertGreater(globe.project(137.0, 37.5, 80, 40)[0], 40)
        self.assertLess(globe.project(127.0, 47.5, 80, 40)[1], 20)

    def test_render_is_braille_of_the_asked_size_and_changes_when_turned(self):
        globe = tui.Globe()
        first = globe.render(40, 20)
        self.assertEqual(len(first), 20)
        self.assertTrue(all(len(row) == 40 for row in first))
        self.assertTrue(all(ch == " " or 0x2800 < ord(ch) <= 0x28FF for row in first for ch in row))
        self.assertGreater(sum(ch != " " for row in first for ch in row), 80)
        globe.lon += 90
        self.assertNotEqual(globe.render(40, 20), first)

    def test_aircraft_moves_along_its_heading(self):
        stamp = datetime(2026, 12, 30, 6, 0, tzinfo=timezone.utc)
        plane = {"lon": 10.0, "lat": 0.0, "speed_kt": 600, "heading": 90, "position_time": stamp.isoformat()}
        lon, lat = tui.move_on(plane, stamp.timestamp() + 60, False)
        self.assertAlmostEqual(lon - 10.0, 10 / 60, delta=0.01)  # 600 knots = 10 nautical miles a minute = 1/6 degree at the equator
        self.assertAlmostEqual(lat, 0.0, delta=0.001)
        self.assertEqual(tui.move_on(plane, stamp.timestamp() + 60, True), (10.0, 0.0))  # stale data: no guessing


class LinkTests(unittest.TestCase):
    def test_server_names(self):
        for good in ("user@192.168.0.10", "some-user@10.0.0.7", "Debian@100.64.0.9", "myserver", "user@host.example:2222", "user@[fe80::1]"):
            self.assertTrue(tui.SERVER_NAME.match(good), good)
        for bad in ("-oProxyCommand=evil", "user@host; rm -rf ~", "a b", "", "$(id)"):
            self.assertFalse(tui.SERVER_NAME.match(bad), bad)
        self.assertEqual(tui.Link(None, ["ok@host", "-bad", "x y"]).servers, ["ok@host"])

    def test_the_servers_address_stays_off_the_screen(self):
        link = tui.Link(None, ["someone@192.168.7.7"])
        link.source = tui.Source("http://127.0.0.1:1")
        link.tunnel = object()
        link.label = "someone@192.168.7.7"
        link.error = "someone@192.168.7.7: ssh: connect to host 192.168.7.7 port 22: Connection timed out"
        app = tui.App(link, {}, "en", False)
        self.assertEqual(app.server_text(), "SSH")
        hidden = app.private(link.error)
        self.assertNotIn("192.168.7.7", hidden)
        self.assertNotIn("someone", hidden)
        self.assertIn("Connection timed out", hidden)
        app.show_server = True
        self.assertEqual(app.server_text(), "someone@192.168.7.7")
        self.assertEqual(app.private(link.error), link.error)

    def test_the_tunnel_takes_the_servers_port_when_it_is_free(self):
        import socket

        with socket.socket() as taken:
            try:
                taken.bind(("127.0.0.1", tui.SERVER_PORT))
            except OSError:
                self.skipTest("the port is in use on this machine")
            self.assertNotIn(tui.local_port(), (0, tui.SERVER_PORT))  # busy: any other free port
        self.assertEqual(tui.local_port(), tui.SERVER_PORT)

    def test_a_given_folder_is_used_as_it_is(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample_folder(tmp)
            link = tui.Link(tmp, [])
            self.assertTrue(link.ready())
            self.assertTrue(link.source.answers())
            self.assertEqual(len(link.source.load_all()["stories"]["stories"]), 1)
            link.close()
            self.assertTrue(link.ready())

    def test_settings_are_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get("XDG_CONFIG_HOME")
            os.environ["XDG_CONFIG_HOME"] = tmp
            try:
                self.assertEqual(tui.load_config(), {})
                tui.save_config({"servers": ["user@host"], "lang": "ko"})
                self.assertEqual(tui.load_config()["servers"], ["user@host"])
            finally:
                if old is None:
                    del os.environ["XDG_CONFIG_HOME"]
                else:
                    os.environ["XDG_CONFIG_HOME"] = old

    def test_server_option_is_remembered(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample_folder(tmp)
            env = {"PATH": "/usr/bin:/bin", "XDG_CACHE_HOME": tmp, "XDG_CONFIG_HOME": tmp, "HOME": tmp}
            done = subprocess.run([sys.executable, PROGRAM, "--server", "user@192.168.0.10", "--url", tmp, "--once", "60x20"],
                                  capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertEqual(json.loads((Path(tmp) / "renbode" / "tui.json").read_text())["servers"], ["user@192.168.0.10"])
            # Given again, the addresses replace the remembered ones, in the order given.
            subprocess.run([sys.executable, PROGRAM, "--server", "Debian@100.64.0.9", "--server", "Debian@10.0.0.7", "--server", "Debian@100.64.0.9",
                            "--url", tmp, "--once", "60x20"], capture_output=True, env=env, check=True)
            self.assertEqual(json.loads((Path(tmp) / "renbode" / "tui.json").read_text())["servers"], ["Debian@100.64.0.9", "Debian@10.0.0.7"])
            bad = subprocess.run([sys.executable, PROGRAM, "--server", "-oProxyCommand=x", "--url", tmp, "--once", "60x20"],
                                 capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(bad.returncode, 2)


class ServerVoiceTests(unittest.TestCase):
    VOICES = [{"id": "f1", "languages": ["ko", "en"]}, {"id": "m1", "languages": ["ko", "en"]}, {"id": "gemini", "languages": ["ko"]}]

    def app(self, lang="ko", kind="auto", players=True):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        sample_folder(self.tmp.name)
        app = tui.App(tui.Link(self.tmp.name, []), {"voice_kind": kind}, lang, False)
        app.voice.players = [("true", [], ("mp3", "wav"))] if players else []
        app.data = {"voices": self.VOICES, "alerts": []}
        return app

    def test_which_file_says_an_alert(self):
        full = {"audio": {"f1": {"ko": "audio/alerts/a.f1.ko.mp3"}, "m1": {"ko": "audio/alerts/a.m1.ko.mp3"}, "gemini": {"ko": "audio/alerts/a.gemini.ko.wav"}}}
        self.assertEqual(self.app().sound_for(full), ("audio/alerts/a.f1.ko.mp3", True))
        self.assertEqual(self.app(kind="m1").sound_for(full), ("audio/alerts/a.m1.ko.mp3", True))
        self.assertEqual(self.app(kind="gemini").sound_for(full), ("audio/alerts/a.gemini.ko.wav", True))
        only_f1 = {"audio": {"f1": {"ko": "audio/alerts/a.f1.ko.mp3"}}}
        self.assertEqual(self.app(kind="gemini").sound_for(only_f1), ("audio/alerts/a.f1.ko.mp3", True))  # another server voice
        self.assertEqual(self.app().sound_for({}), (None, True))                 # not made yet: worth waiting for
        self.assertEqual(self.app(kind="device").sound_for(full), (None, False))
        self.assertEqual(self.app(players=False).sound_for(full), (None, False))  # nothing here can play a file
        self.assertEqual(self.app(lang="zh").sound_for(full), (None, False))      # the server has no Chinese voice
        self.assertEqual(self.app(kind="gemini", lang="en").sound_for({"audio": {"f1": {"en": "audio/alerts/a.f1.en.mp3"}}}),
                         ("audio/alerts/a.f1.en.mp3", True))

    def test_only_sound_files_of_alerts_are_fetched(self):
        app = self.app()
        for bad in ("../state/feeds.json", "audio/alerts/../../x.mp3", "audio/alerts/a.f1.ko.exe", "/etc/passwd", "audio/briefing.mp3", ""):
            self.assertFalse(app.voice.can_play(bad), bad)
        self.assertEqual(app.sound_for({"audio": {"f1": {"ko": "../state/feeds.json"}}}), (None, True))

    def test_the_choice_goes_round_and_is_remembered(self):
        app = self.app()
        seen = []
        for _ in range(6):
            app.next_kind()
            seen.append(app.voice_kind)
        self.assertEqual(seen, ["f1", "m1", "gemini", "device", "auto", "f1"])
        self.assertEqual(app.config["voice_kind"], "f1")
        english = self.app(lang="en")
        english.next_kind(); english.next_kind(); english.next_kind()
        self.assertEqual(english.voice_kind, "device")  # English has no Gemini voice

    def test_a_file_is_played_and_a_missing_one_is_not(self):
        app = self.app()
        folder = Path(self.tmp.name) / "data" / "audio" / "alerts"
        folder.mkdir(parents=True)
        (folder / "a.f1.ko.mp3").write_bytes(b"x" * 2000)
        self.assertTrue(app.voice._play(app.link.source, "audio/alerts/a.f1.ko.mp3"))
        self.assertFalse(app.voice._play(app.link.source, "audio/alerts/missing.f1.ko.mp3"))
        app.voice.players = [("false", [], ("mp3", "wav"))]   # a player that fails: the caller reads the text instead
        self.assertFalse(app.voice._play(app.link.source, "audio/alerts/a.f1.ko.mp3"))


class OneFrameTests(unittest.TestCase):
    def test_every_size_fills_the_terminal_exactly_and_uses_no_colour(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample_folder(tmp)
            for size in ("200x60", "150x46", "120x36", "100x34", "80x30", "80x24", "60x16", "40x10", "30x8", "20x5"):
                cols, rows = (int(n) for n in size.split("x"))
                out = one_frame(tmp, size)
                self.assertIsNone(re.search(r"\x1b\[[0-9;]*[34][0-9][;m]", out), f"{size}: a colour code was written")
                plain = re.sub(r"\x1b\[[0-9;]*m", "", out).rstrip("\n").split("\n")
                self.assertEqual(len(plain), rows, size)
                for row in plain:
                    self.assertEqual(tui.text_width(row), cols, size)

    def test_big_terminal_shows_globe_numbers_breaking_list_and_detail(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample_folder(tmp)
            plain = re.sub(r"\x1b\[[0-9;]*m", "", one_frame(tmp, "150x46"))
            self.assertIn("국경 인근 공습 보도", plain)                 # breaking line, list row and detail title
            self.assertGreaterEqual(plain.count("국경 인근 공습 보도"), 3)
            self.assertIn("Strike reported near the border", plain)     # the publisher's own headline in the detail
            self.assertIn("실시간", plain)
            self.assertIn("수단", plain)
            self.assertTrue(any(0x2800 < ord(ch) <= 0x28FF for ch in plain), "no globe was drawn")
            self.assertIn("╭─ 보도 (1) ", plain)

    def test_small_terminal_drops_the_globe_but_keeps_the_news(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample_folder(tmp)
            plain = re.sub(r"\x1b\[[0-9;]*m", "", one_frame(tmp, "60x16"))
            self.assertFalse(any(0x2800 < ord(ch) <= 0x28FF for ch in plain))
            self.assertIn("국경 인근 공습 보도", plain)

    def test_keys_change_the_view(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample_folder(tmp)
            old = {k: os.environ.get(k) for k in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME")}
            os.environ.update(XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp)
            try:
                app = tui.App(tui.Link(tmp, []), {}, "ko", False)
                self.assertTrue(app.load_once())
                self.assertEqual(app.state, "live")
                screen = tui.Screen(120, 40)
                app.key("3")
                self.assertEqual(app.mode, 2)
                app.key("tab")
                self.assertEqual(app.mode, 0)
                app.key("g")
                app.draw(screen, 0.0)
                self.assertEqual(app.only, "globe")
                app.key("esc")
                self.assertEqual(app.only, "")
                app.key("2")
                app.key("enter")
                self.assertEqual(app.target, (30, 15))
                app.key("l")
                self.assertEqual(app.lang, "de")
                self.assertEqual(tui.load_config()["lang"], "de")
                self.assertFalse(app.key("q"))
            finally:
                for key, value in old.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value


if __name__ == "__main__":
    unittest.main()
