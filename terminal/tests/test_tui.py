# SPDX-License-Identifier: AGPL-3.0-only
"""Tests of the terminal version that need neither a terminal nor the network."""
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "terminal"))
import renbode_tui as tui  # noqa: E402


class TextTests(unittest.TestCase):
    def test_wide_characters_count_two_columns(self):
        self.assertEqual(tui.text_width("속보 A"), 6)
        self.assertEqual(tui.text_width("café"), 4)
        self.assertEqual(tui.clip("미국, 쿠바에 군사 공격", 10), "미국, 쿠…")
        self.assertLessEqual(tui.text_width(tui.clip("미국, 쿠바에 군사 공격", 10)), 10)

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
            for key in ("min", "hour", "day", "outlets"):
                self.assertIn("{n}", tui.TEXT[code][key], f"{code}.{key}")


class SunTests(unittest.TestCase):
    def test_sun_is_where_the_calendar_says(self):
        lat, lon = tui.subsolar(datetime(2026, 12, 21, 12, 0, tzinfo=timezone.utc).timestamp())
        self.assertAlmostEqual(lat, -23.44, delta=0.1)   # December solstice
        self.assertLess(abs(lon), 2.0)                   # noon at Greenwich, give or take the equation of time
        lat, _ = tui.subsolar(datetime(2026, 3, 20, 15, 0, tzinfo=timezone.utc).timestamp())
        self.assertLess(abs(lat), 0.3)                   # March equinox
        _, lon = tui.subsolar(datetime(2026, 6, 21, 0, 0, tzinfo=timezone.utc).timestamp())
        self.assertGreater(abs(lon), 175)                # midnight at Greenwich: the sun is over the date line


class GlobeTests(unittest.TestCase):
    def test_centre_projects_to_the_middle_and_far_side_is_hidden(self):
        globe = tui.Globe(tui.Earth(None))
        globe.lon, globe.lat = 127.0, 37.5
        x, y = globe.project(127.0, 37.5, 80, 60)
        self.assertAlmostEqual(x, 40, delta=0.01)
        self.assertAlmostEqual(y, 30, delta=0.01)
        self.assertIsNone(globe.project(-53.0, -37.5, 80, 60))
        east = globe.project(137.0, 37.5, 80, 60)
        north = globe.project(127.0, 47.5, 80, 60)
        self.assertGreater(east[0], 40)
        self.assertLess(north[1], 30)

    def test_render_fills_every_pixel_and_night_is_darker_than_day(self):
        blob = b"RBE1" + (2).to_bytes(2, "little") + (1).to_bytes(2, "little") + __import__("zlib").compress(bytes([200, 200, 200, 0] * 2))
        earth = tui.Earth(blob)
        self.assertTrue(earth.loaded)
        globe = tui.Globe(earth)
        noon = datetime(2026, 3, 20, 12, 0, tzinfo=timezone.utc).timestamp()
        globe.lon, globe.lat = 0.0, 0.0
        day = globe.render(40, 40, noon)
        globe.lon = 180.0
        night = globe.render(40, 40, noon)
        self.assertEqual(len(day), 1600)
        middle = 20 * 40 + 20
        self.assertGreater(sum(day[middle]), 500)
        self.assertLess(sum(night[middle]), 200)

    def test_broken_picture_is_refused(self):
        self.assertFalse(tui.Earth(b"nope").loaded)
        self.assertFalse(tui.Earth(b"RBE1" + (5).to_bytes(2, "little") * 2 + __import__("zlib").compress(b"short")).loaded)

    def test_aircraft_moves_along_its_heading(self):
        stamp = datetime(2026, 12, 30, 6, 0, tzinfo=timezone.utc)
        plane = {"lon": 10.0, "lat": 0.0, "speed_kt": 600, "heading": 90, "position_time": stamp.isoformat()}
        lon, lat = tui.move_on(plane, stamp.timestamp() + 60, False)
        self.assertAlmostEqual(lon - 10.0, 10 / 60, delta=0.01)  # 600 knots = 10 nautical miles a minute = 1/6 degree at the equator
        self.assertAlmostEqual(lat, 0.0, delta=0.001)
        self.assertEqual(tui.move_on(plane, stamp.timestamp() + 60, True), (10.0, 0.0))  # stale data: no guessing


class OneFrameTests(unittest.TestCase):
    def test_one_frame_from_a_folder(self):
        now = datetime.now(timezone.utc).isoformat()
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir()
            story = {"id": "s1", "title": "Strike reported near the border", "titles": {"ko": "국경 인근 공습 보도"}, "updated": now, "published": now,
                     "countries": ["SD"], "sources": [{"id": "a", "name": "Example News", "type": "wire", "url": "https://example.org/1"}],
                     "report_count": 3, "reports": [], "credibility": {"score": 70, "level": "medium", "factors": {}}, "priority": "high"}
            (data / "stories.json").write_text(json.dumps({"generated_at": now, "sources_total": 1, "sources_reached": 1, "stories": [story],
                                                            "countries": {"SD": {"lat": 15, "lon": 30, "n3": "729", "names": {"en": "Sudan", "ko": "수단"}}}}))
            (data / "alerts.json").write_text(json.dumps({"alerts": [{"story_id": "s1", "title": story["title"], "titles": story["titles"], "time": now,
                                                                      "credibility": 70, "countries": ["SD"], "outlets": 3}]}))
            env = {"PATH": "/usr/bin:/bin", "XDG_CACHE_HOME": tmp, "HOME": tmp}
            done = subprocess.run([sys.executable, str(ROOT / "terminal" / "renbode_tui.py"), "--url", tmp, "--lang", "ko", "--colors", "true", "--once", "120x36"],
                                  capture_output=True, text=True, env=env, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            rows = done.stdout.rstrip("\n").split("\n")
            self.assertEqual(len(rows), 36)
            plain = __import__("re").sub(r"\x1b\[[0-9;]*m", "", done.stdout)
            self.assertIn("국경 인근 공습 보도", plain)   # the breaking line, in Korean
            self.assertIn("수단 3", plain)                # the country on the globe with its report count
            self.assertIn("실시간", plain)
            for row in plain.rstrip("\n").split("\n"):
                self.assertEqual(tui.text_width(row), 120)


if __name__ == "__main__":
    unittest.main()
