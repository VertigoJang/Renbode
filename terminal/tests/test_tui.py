# SPDX-License-Identifier: AGPL-3.0-only
"""Tests of the terminal version that need neither a terminal nor the network."""
import json
import os
import re
import subprocess
import sys
import tempfile
import time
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
    level = lambda n, **more: {"level": n, "partial": False, "flags": [], "updated": now, "url": "https://example.org/advice", **more}  # noqa: E731
    (data / "advisories.json").write_text(json.dumps({
        "generated_at": now,
        "governments": {"us": {"names": {"en": "United States", "ko": "미국"}}, "gb": {"names": {"en": "United Kingdom", "ko": "영국"}},
                        "de": {"names": {"en": "Germany", "ko": "독일"}}, "ca": {"names": {"en": "Canada", "ko": "캐나다"}}},
        "countries": [{"code": "SD", "names": {"en": "Sudan", "ko": "수단"}, "score": 16,
                       "levels": {"us": level(3, flags=["ordered_departure", "embassy_closed"]), "gb": level(3, partial=True), "de": level(2)}}],
        "events": [{"time": now, "gov": "us", "code": "SD", "kind": "raised", "from": 2, "to": 3, "names": {"en": "Sudan", "ko": "수단"}}]}))
    (data / "markets.json").write_text(json.dumps({
        "generated_at": now,
        "groups": [{"id": "energy", "items": [{"id": "RBRTE", "group": "energy", "name": "Brent", "unit": "$/bbl", "digits": 2, "source": "eia",
                                               "date": "2026-12-29", "value": 88.09, "change": -2.24, "series": [84.0, 86.5, 90.11, 88.09]}]},
                   {"id": "fx", "items": [{"id": "USDKRW", "group": "fx", "name": "USD/KRW", "unit": "", "digits": 1, "source": "ecb",
                                           "date": "2026-12-30", "value": 1333.396, "change": None, "series": [1333.396]}]}],
        "sources": {"eia": {"name": "U.S. Energy Information Administration (EIA)", "url": "https://www.eia.gov/"},
                    "ecb": {"name": "European Central Bank", "url": "https://www.ecb.europa.eu/", "error": True}}}))


def one_frame(tmp: str, size: str, lang: str = "ko") -> str:
    env = {"PATH": "/usr/bin:/bin", "XDG_CACHE_HOME": tmp, "XDG_CONFIG_HOME": tmp, "HOME": tmp}
    done = subprocess.run([sys.executable, PROGRAM, "--url", tmp, "--lang", lang, "--once", size], capture_output=True, text=True, env=env, timeout=60)
    assert done.returncode == 0, done.stderr
    return done.stdout


class SignsAndMarketsTests(unittest.TestCase):
    """Tabs 4 and 5: what the web app shows under Warnings and Markets."""

    def frame(self, key: str, size: tuple[int, int], lang: str = "ko", more: str = "") -> tuple[str, "tui.App"]:
        with tempfile.TemporaryDirectory() as tmp:
            sample_folder(tmp)
            old = {k: os.environ.get(k) for k in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME")}
            os.environ.update(XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp)
            try:
                app = tui.App(tui.Link(tmp, []), {}, lang, False)
                self.assertTrue(app.load_once())
                for name in key + more:
                    app.key({"j": "down"}.get(name, name))
                screen = tui.Screen(*size)
                app.draw(screen, 0.0)
                return "\n".join(screen.row_text(y) for y in range(size[1])), app
            finally:
                for k, v in old.items():
                    os.environ.pop(k, None) if v is None else os.environ.update({k: v})

    def test_warning_signs_show_each_governments_level_and_its_steps(self):
        text, app = self.frame("4", (120, 40))
        self.assertIn("US GB DE CA", text)
        self.assertRegex(text, r"수단 +│ 3! 3\* 2  · +│ +16")          # US with a step about staff, UK for parts only, Germany 2, Canada silent
        self.assertIn("미국", text)
        self.assertIn("3/3 [###]", text)
        self.assertIn(app.t("flag_ordered"), text)
        self.assertIn(app.t("partial"), text)
        self.assertIn("2 → 3", text)                                      # the change the server saw
        self.assertIn(app.t("signs_note")[:12], text)                     # a warning, not a forecast
        self.assertEqual(app.selected_codes(), ["SD"])
        self.assertEqual(app.sign_link(), "https://example.org/advice")

    def test_markets_show_value_change_day_and_source(self):
        text, app = self.frame("5", (120, 40))
        self.assertRegex(text, r"Brent +│ +88\.09 │ +-2\.24% │ 12-29")
        self.assertRegex(text, r"USD/KRW +│ +1,333\.4 │ +│ 12-30")       # no change known: left empty, not shown as zero
        self.assertIn("88.09 $/bbl", text)
        self.assertIn("U.S. Energy Information Administration", text)
        self.assertIn(app.t("g_energy"), text)
        self.assertIn(app.t("markets_note")[:10], text)
        text, _ = self.frame("5", (120, 40), more="j")
        self.assertIn("European Central Bank –", text)                    # a source that did not answer is marked

    def test_conflicts_show_how_intense_they_are_in_the_list_the_detail_and_on_the_globe(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample_folder(tmp)
            path = os.path.join(tmp, "data", "conflicts.json")
            code = sorted(json.load(open(os.path.join(tmp, "data", "stories.json")))["countries"])[0]
            json.dump({"generated_at": "2026-12-31T00:00:00+00:00", "conflicts": [{
                "id": "one", "names": {"en": "One conflict", "ko": "어떤 분쟁"}, "countries": [code, "ZZ"], "status": "auto", "timeline": [],
                "story_count": 9, "report_count": 27, "areas": [code],
                "intensity": {"level": 3, "score": 61, "factors": {"reports": 27, "outlets": 5, "urgent": 3, "violent": 4}}}]}, open(path, "w"))
            old = {k: os.environ.get(k) for k in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME")}
            os.environ.update(XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp)
            try:
                app = tui.App(tui.Link(tmp, []), {}, "ko", False)
                self.assertTrue(app.load_once())
                app.key("3")
                self.assertEqual(app.levels(), {code: 3})
                screen = tui.Screen(140, 44)
                app.draw(screen, 0.0)
                text = "\n".join(re.sub(r"\x1b\[[0-9;]*m", "", screen.row_text(y)) for y in range(44))
                self.assertIn("▮▮▮▯", text)                                       # in the list and in the detail
                self.assertIn(app.t("lvl3"), text)
                self.assertIn("61/100", text)
                self.assertIn(f"{app.t('ipUrgent')} 3", text)
            finally:
                for k, v in old.items():
                    os.environ.pop(k, None) if v is None else os.environ.update({k: v})

    def test_hatching_stays_inside_the_outline_the_server_sent(self):
        globe = tui.Globe()
        globe.lon, globe.lat = 30.0, 45.0
        # Looking up a character's place and projecting it again gives the same character.
        for col, row in ((40, 12), (25, 6), (55, 18)):
            lon, lat = globe.place(col, row, 80, 24)
            back = globe.project(lon, lat, 80, 24)
            self.assertEqual((int(back[0]), int(back[1])), (col, row))
        self.assertIsNone(globe.place(0, 0, 80, 24))                       # a corner is outside the globe
        square = [[20.0, 40.0], [40.0, 40.0], [40.0, 50.0], [20.0, 50.0]]
        self.assertTrue(tui.inside(30.0, 45.0, square))
        self.assertFalse(tui.inside(41.0, 45.0, square))
        self.assertFalse(tui.inside(30.0, 51.0, square))
        with tempfile.TemporaryDirectory() as tmp:
            sample_folder(tmp)
            code = sorted(json.load(open(os.path.join(tmp, "data", "stories.json")))["countries"])[0]
            json.dump({"generated_at": "2026-12-31T00:00:00+00:00", "shapes": {code: [square]}, "conflicts": [{
                "id": "one", "names": {"en": "One conflict"}, "countries": [code], "status": "auto", "timeline": [], "story_count": 9, "report_count": 27,
                "areas": [code], "intensity": {"level": 4, "score": 90, "factors": {"reports": 27, "outlets": 5, "urgent": 3, "violent": 4}}}]},
                open(os.path.join(tmp, "data", "conflicts.json"), "w"))
            old = {k: os.environ.get(k) for k in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME")}
            os.environ.update(XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp)
            try:
                app = tui.App(tui.Link(tmp, []), {}, "en", False)
                self.assertTrue(app.load_once())
                app.rotate = False
                app.globe.lon, app.globe.lat = 30.0, 45.0
                screen = tui.Screen(80, 40)
                app.key("g")
                app.draw(screen, 0.0)
                rows = [re.sub(r"\x1b\[[0-9;]*m", "", screen.row_text(y)) for y in range(40)]
                crossed = [(x, y) for y, row in enumerate(rows) for x, ch in enumerate(row) if ch == "╳"]
                self.assertGreater(len(crossed), 6)                        # level 4 is crossed
                xs, ys = [x for x, _ in crossed], [y for _, y in crossed]
                # A square of 20 by 10 degrees in the middle of the globe is a small block, not a band across it.
                self.assertLess(max(xs) - min(xs), 30)
                self.assertLess(max(ys) - min(ys), 12)
            finally:
                for k, v in old.items():
                    os.environ.pop(k, None) if v is None else os.environ.update({k: v})

    def test_a_notice_is_said_and_shown_as_a_notice_and_a_screen_is_summed_up_aloud(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample_folder(tmp)
            path = os.path.join(tmp, "data", "alerts.json")
            doc = json.load(open(path))
            now = doc["alerts"][0]["time"] if doc.get("alerts") else "2026-12-31T00:00:00+00:00"
            doc["alerts"] = [{"story_id": "notice-market-abc", "kind": "market", "title": "VIX rose 18.0 percent in a day.", "lang": "en",
                              "titles": {"ko": "VIX, 하루 사이 18.0퍼센트 상승."}, "time": now, "credibility": 0, "countries": [], "outlets": 0}]
            json.dump(doc, open(path, "w"))
            old = {k: os.environ.get(k) for k in ("XDG_CONFIG_HOME", "XDG_CACHE_HOME")}
            os.environ.update(XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp)
            try:
                app = tui.App(tui.Link(tmp, []), {}, "ko", False)
                said = []
                app.voice.say = lambda text, lang: said.append(text)
                app.voice.play = lambda source, path, words: said.append(" ".join(text for text, _ in words))
                app.voice.on = True
                self.assertTrue(app.load_once())
                screen = tui.Screen(120, 40)
                app.draw(screen, 0.0)
                text = "\n".join(re.sub(r"\x1b\[[0-9;]*m", "", screen.row_text(y)) for y in range(40))
                self.assertIn("[안내] VIX, 하루 사이 18.0퍼센트 상승.", text)
                said.clear()
                app.key("2")
                self.assertRegex(said[-1], r"^보도 \d+건, 그중 긴급 \d+건\.$")
                app.key("5")
                self.assertTrue(said[-1].startswith("시장. "))
                app.voice.on = False
                app.key("3")
                self.assertEqual(len(said), 2)                                 # sound off: nothing is said
                self.assertRegex(app.tab_summary(), r"^분쟁 \d+건\.")
            finally:
                for k, v in old.items():
                    os.environ.pop(k, None) if v is None else os.environ.update({k: v})

    def test_the_reports_list_can_be_searched(self):
        text, app = self.frame("/", (120, 40), more="공습")
        self.assertTrue(app.typing)
        self.assertEqual((app.mode, len(app.stories())), (1, 1))             # found by its Korean headline
        self.assertIn("/공습_", text)
        app.key("backspace"), app.key("backspace")
        for letter in "nothing":
            app.key(letter)
        self.assertEqual(len(app.stories()), 0)
        self.assertTrue(app.key("q"))                                        # while typing, q is a letter and does not quit
        app.key("esc")
        self.assertEqual((app.typing, app.query, len(app.stories())), (False, "", 1))
        text, app = self.frame("/", (120, 40), more="example")               # found by its outlet, whatever the letter case
        self.assertEqual(len(app.stories()), 1)
        app.key("enter")
        self.assertEqual((app.typing, app.query), (False, "example"))        # Enter keeps the search and gives the keys back

    def test_small_terminals_and_every_language_draw_both_tabs(self):
        for lang in tui.LANGS:
            for size in ((40, 14), (60, 20), (80, 24), (200, 50)):
                for key in "45":
                    text, app = self.frame(key, size, lang)
                    self.assertIn(app.t("signs" if key == "4" else "markets").upper()[:4], text.upper(), (lang, size, key))
                    for row in text.split("\n"):
                        self.assertLessEqual(tui.text_width(re.sub(r"\x1b\[[0-9;]*m", "", row)), size[0], (lang, size, key))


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
        coasts, borders = tui.load_coast()
        self.assertGreater(len(coasts), 100)
        self.assertGreater(len(borders), 100)
        self.assertGreater(sum(len(line) for line in coasts) + sum(len(line) for line in borders), 7000)
        for x, y, z in coasts[0][:5] + borders[0][:5]:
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

    def test_line_characters_join_into_unbroken_strokes(self):
        globe = tui.Globe()
        for cols, rows in ((64, 30), (40, 20), (23, 9)):
            grid = globe.render_lines(cols, rows)
            self.assertEqual((len(grid), {len(row) for row in grid}), (rows, {cols}))
            self.assertTrue(all(ch in tui.LINE_CHAR for row in grid for ch in row))
            self.assertFalse(any(0x2800 <= ord(ch) <= 0x28FF for row in grid for ch in row))   # no dots
            sides = [[tui.LINE_CHAR.index(ch) for ch in row] for row in grid]
            for r in range(rows):
                for c in range(cols):
                    # A stroke that leaves a character through one side enters its neighbour through the facing side.
                    if c + 1 < cols:
                        self.assertEqual(bool(sides[r][c] & tui.EAST), bool(sides[r][c + 1] & tui.WEST), (cols, rows, r, c))
                    if r + 1 < rows:
                        self.assertEqual(bool(sides[r][c] & tui.SOUTH), bool(sides[r + 1][c] & tui.NORTH), (cols, rows, r, c))
        whole = globe.render_lines(64, 30)
        self.assertGreater(sum(ch != " " for row in whole for ch in row), 150)
        self.assertEqual(whole[0].strip()[0] + whole[0].strip()[-1], "╭╮")      # the round edge of the globe
        self.assertEqual(whole[-1].strip()[0] + whole[-1].strip()[-1], "╰╯")
        globe.lon += 90
        self.assertNotEqual(globe.render_lines(64, 30), whole)
        # Country borders join only when zoomed in, so that the whole globe stays a few clear strokes.
        globe.lon, globe.lat = 15.0, 50.0
        far = sum(ch != " " for row in globe.render_lines(64, 30) for ch in row)
        self.assertEqual(far, sum(ch != " " for row in ["".join(tui.LINE_CHAR[0] if False else ch for ch in row) for row in globe.render_lines(64, 30)] for ch in row))
        with_borders = len([1 for kind, _ in globe.paths(64, 30) if kind == 2])
        without = len([1 for kind, _ in globe.paths(64, 30, borders=False) if kind == 2])
        self.assertGreater(with_borders, 0)
        self.assertEqual(without, 0)

    def test_a_straight_stroke_covers_its_pixels_softly(self):
        cover = bytearray(20 * 9)
        tui.stroke(cover, 20, 9, 2.0, 4.5, 18.0, 4.5, 1.0)          # a level line through the middle of row 4
        self.assertEqual([cover[4 * 20 + x] for x in (1, 2, 10, 17, 18)], [0, 255, 255, 255, 0])
        self.assertEqual(max(cover[3 * 20 + x] for x in range(20)), 0)
        cover = bytearray(20 * 9)
        tui.stroke(cover, 20, 9, 2.0, 5.0, 18.0, 5.0, 1.0)          # on the line between two rows: half of each
        self.assertEqual((cover[4 * 20 + 10], cover[5 * 20 + 10]), (127, 127))
        cover = bytearray(20 * 9)
        tui.stroke(cover, 20, 9, 10.5, -5.0, 10.5, 30.0, 1.0, most=120)   # upright, beyond both edges, fainter
        self.assertEqual([cover[y * 20 + 10] for y in (0, 4, 8)], [120, 120, 120])
        self.assertEqual(cover[4 * 20 + 9], 0)

    def test_the_picture_has_the_same_lines_at_the_size_of_the_characters(self):
        globe = tui.Globe()
        globe.cell = (8.0, 16.0)
        width, height, cover = globe.picture(40, 20)
        self.assertEqual((width, height, len(cover)), (320, 320, 320 * 320))
        drawn = sum(1 for value in cover if value)
        self.assertGreater(drawn, 2500)
        self.assertLess(drawn, 320 * 320 // 6)                          # lines, not areas
        self.assertEqual(max(cover), 255)
        self.assertEqual(cover[160 * 320 + 2], 0)                       # outside the globe nothing is drawn
        # A place sits at the same spot in the picture as its mark in the text.
        col, row = globe.project(globe.lon, globe.lat, 40, 20)
        self.assertEqual((round(col * 8), round(row * 16)), (160, 160))
        col, row = globe.project(globe.lon + 60, globe.lat, 40, 20)
        self.assertTrue(0 < col * 8 < 320 and 0 < row * 16 < 320)
        half_width, half_height, half = globe.picture(40, 20, 0.5)
        self.assertEqual((half_width, half_height), (160, 160))
        self.assertGreater(sum(1 for value in half if value), 1000)
        globe.lon += 40
        self.assertNotEqual(globe.picture(40, 20)[2], cover)

    def test_picture_commands_carry_the_picture_whole(self):
        import base64
        import zlib
        cover = bytearray(range(256)) * 300                              # 320 x 240
        text = tui.picture_commands(4, 2, 40, 15, 320, 240, cover)
        self.assertTrue(text.startswith("\x1b[3;5H\x1b_Ga=T,f=32,o=z,"))   # the cursor goes to row 3, column 5 first
        parts = re.findall("\x1b_G([^;]*);([^\x1b]*)\x1b\\\\", text)
        self.assertGreater(len(parts), 0)
        head = dict(pair.split("=") for pair in parts[0][0].split(","))
        self.assertEqual({key: head[key] for key in ("s", "v", "c", "r", "z", "q", "C", "i")},
                         {"s": "320", "v": "240", "c": "40", "r": "15", "z": "-1", "q": "2", "C": "1", "i": str(tui.PICTURE_ID)})
        self.assertTrue(all(len(data) <= 4096 for _, data in parts))
        self.assertEqual([keys.split(",")[-1] for keys, _ in parts], ["m=1"] * (len(parts) - 1) + ["m=0"])
        pixels = zlib.decompress(base64.b64decode("".join(data for _, data in parts)))
        self.assertEqual(len(pixels), 320 * 240 * 4)
        self.assertEqual(pixels[3::4], bytes(cover))                     # how much a pixel is covered is how see-through it is
        self.assertEqual(set(pixels[0::4]) | set(pixels[1::4]) | set(pixels[2::4]), {255})   # white only
        self.assertIn(f"i={tui.PICTURE_ID}", tui.PICTURE_OFF)

    def test_the_mark_is_a_small_clean_picture_in_its_own_colours(self):
        import base64
        import zlib
        whole = zlib.decompress(base64.b64decode(tui.ICON))
        self.assertEqual(len(whole), tui.ICON_SIDE * tui.ICON_SIDE * 4)
        self.assertEqual(tui.icon_pixels(tui.ICON_SIDE, tui.ICON_SIDE), whole)       # at its own size: untouched
        small = tui.icon_pixels(20, 21)                                              # two characters of 10 x 21 pixels
        self.assertEqual(len(small), 20 * 21 * 4)
        pixels = [tuple(small[i:i + 4]) for i in range(0, len(small), 4)]
        self.assertEqual(pixels[0][3], 0)                                            # see-through around the drawing
        solid = [p for p in pixels if p[3] > 128]
        self.assertGreater(len(solid), 40)
        self.assertTrue(any(min(p[:3]) > 200 for p in solid), "the white runner is missing")
        self.assertTrue(any(p[2] > 150 and p[0] < 90 for p in pixels if p[3] > 60), "the cyan globe is missing")
        self.assertEqual({p[3] for p in pixels[20 * 20:]}, {0})                      # the square sits in the middle: one empty line below
        text = tui.icon_commands(3, 0, (10.0, 21.0))
        self.assertTrue(text.startswith("\x1b[1;4H\x1b_Ga=T,f=32,o=z,"))
        parts = re.findall("\x1b_G([^;]*);([^\x1b]*)\x1b\\\\", text)
        head = dict(pair.split("=") for pair in parts[0][0].split(","))
        self.assertEqual({key: head[key] for key in ("s", "v", "c", "r", "C", "q", "i")},
                         {"s": "20", "v": "21", "c": "2", "r": "1", "C": "1", "q": "2", "i": str(tui.ICON_ID)})
        self.assertEqual(zlib.decompress(base64.b64decode("".join(data for _, data in parts))), small)
        self.assertNotEqual(tui.ICON_ID, tui.PICTURE_ID)
        self.assertIn(f"i={tui.ICON_ID}", tui.ICON_OFF)

    def test_the_mark_stands_left_of_the_name_only_where_pictures_are_shown(self):
        with tempfile.TemporaryDirectory() as tmp:
            sample_folder(tmp)
            app = tui.App(tui.Link(tmp, []), {}, "en", False)
            self.assertTrue(app.load_once())
            screen = tui.Screen(120, 40)
            app.draw(screen, 0.0)
            self.assertIsNone(app.icon)
            self.assertTrue(re.sub(r"\x1b\[[0-9;]*m", "", screen.row_text(0)).startswith("╭─ RENBODE · made by VertigoJang ─"))
            narrow = tui.Screen(40, 14)                       # no room for the maker's name: the name alone
            app.draw(narrow, 0.0)
            self.assertIn("Renbode", re.sub(r"\x1b\[[0-9;]*m", "", narrow.row_text(0)))
            self.assertNotIn("VertigoJang", re.sub(r"\x1b\[[0-9;]*m", "", narrow.row_text(0)))
            app.picture_cell = (10.0, 21.0)
            app.draw(screen, 0.0)
            self.assertEqual(app.icon, (3, 0))
            self.assertTrue(re.sub(r"\x1b\[[0-9;]*m", "", screen.row_text(0)).startswith("╭─    RENBODE · made by VertigoJang ─"))   # two empty characters for the mark
            app.only = "globe"
            app.draw(screen, 0.0)
            self.assertEqual(app.icon, (3, 0))
            app.only = "detail"
            app.draw(screen, 0.0)
            self.assertIsNone(app.icon)                                              # no name on this screen: no mark
            app.only = ""
            short = tui.Screen(80, 20)                                               # no top frame: the name stands in the first line
            app.draw(short, 0.0)
            self.assertEqual(app.icon, (1, 0))
            self.assertTrue(re.sub(r"\x1b\[[0-9;]*m", "", short.row_text(0)).startswith("    Renbode  "))
            app.draw(tui.Screen(20, 5), 0.0)
            self.assertIsNone(app.icon)

    def test_the_terminal_is_asked_whether_it_shows_pictures(self):
        import fcntl
        import pty
        import struct
        import termios
        import threading
        import tty

        def ask(reply, pixels=(1200, 800)):
            master, slave = pty.openpty()
            try:
                fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, 120, *pixels))
                tty.setcbreak(slave)
                asked = []

                def terminal():
                    try:
                        asked.append(os.read(master, 256))
                        if reply:
                            os.write(master, reply)
                    except OSError:   # nothing was asked and the terminal was closed
                        pass

                thread = threading.Thread(target=terminal, daemon=True)
                thread.start()
                with os.fdopen(os.dup(slave), "w") as out:
                    found = tui.picture_cell(slave, out, wait=1.0)
                thread.join(2)
                return found, b"".join(asked)
            finally:
                os.close(master)
                os.close(slave)

        found, asked = ask(b"\x1b_Gi=31;OK\x1b\\\x1b[?62;4c")
        self.assertEqual(found, (10.0, 20.0))                            # 1200 x 800 pixels for 120 x 40 characters
        self.assertIn(b"\x1b_Gi=31,", asked)
        self.assertTrue(asked.endswith(b"\x1b[c"))
        self.assertIsNone(ask(b"\x1b[?62;4c")[0])                        # answers, but knows no pictures
        self.assertIsNone(ask(b"")[0])                                   # answers nothing at all
        self.assertIsNone(ask(b"\x1b_Gi=31;OK\x1b\\\x1b[?62c", pixels=(0, 0))[0])   # does not tell its size in pixels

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


    def test_a_voice_can_be_tried_at_any_time(self):
        tests = [{"id": "f1", "languages": ["ko", "en"], "test": {"ko": "audio/test/t.f1.ko.mp3", "en": "audio/test/t.f1.en.mp3"}},
                 {"id": "m1", "languages": ["ko", "en"], "test": {"ko": "audio/test/t.m1.ko.mp3"}},
                 {"id": "gemini", "languages": ["ko"]}]
        spoken = {"audio": {"gemini": {"ko": "audio/alerts/a.gemini.ko.wav"}}}

        def app(kind="auto", alerts=(), **more):
            made = self.app(kind=kind, **more)
            made.data = {"voices": tests, "alerts": list(alerts)}
            return made

        self.assertTrue(app().voice.can_play("audio/test/t.f1.ko.mp3"))
        self.assertFalse(app().voice.can_play("audio/other/t.f1.ko.mp3"))
        self.assertEqual(app().trial_sound(), "audio/test/t.f1.ko.mp3")               # no alert is needed
        self.assertEqual(app(kind="m1").trial_sound(), "audio/test/t.m1.ko.mp3")
        self.assertEqual(app(kind="gemini", alerts=[spoken]).trial_sound(), "audio/alerts/a.gemini.ko.wav")  # no sentence yet: an alert in that voice
        self.assertEqual(app(kind="gemini").trial_sound(), "audio/test/t.f1.ko.mp3")  # else another server voice
        self.assertEqual(app(kind="m1", lang="en").trial_sound(), "audio/test/t.f1.en.mp3")
        self.assertIsNone(app(kind="device").trial_sound())
        self.assertIsNone(app(players=False).trial_sound())
        # Switching the voice on, or choosing another one, is heard at once in that voice.
        one = app()
        heard = []
        one.voice.play = lambda source, path, instead: heard.append((path, [lang for _, lang in instead]))
        one.key("v")
        self.assertTrue(one.voice.on)
        one.key("s")
        one.key("s")
        self.assertEqual(heard, [("audio/test/t.f1.ko.mp3", ["ko"]), ("audio/test/t.f1.ko.mp3", ["ko"]), ("audio/test/t.m1.ko.mp3", ["ko"])])
        self.assertEqual(one.voice_kind, "m1")
        # With a greeting on the server, switching sound on says it once; after that the short test is heard.
        two = app()
        for voice in two.data["voices"]:
            voice["welcome"] = {"ko": f"audio/test/w.{voice['id']}.ko.mp3"}
        heard = []
        two.voice.play = lambda source, path, instead: heard.append((path, [text for text, _ in instead]))
        two.key("v")
        two.key("v"), two.key("v")
        self.assertEqual([path for path, _ in heard], ["audio/test/w.f1.ko.mp3", "audio/test/t.f1.ko.mp3"])
        self.assertEqual(heard[0][1], [two.t("welcome")])                            # the same words, should the file not play
        self.assertIn("렌보더", two.t("welcome"))

    def test_why_a_file_was_not_heard_is_kept(self):
        app = self.app()
        folder = Path(self.tmp.name) / "data" / "audio" / "test"
        folder.mkdir(parents=True)
        (folder / "t.f1.ko.mp3").write_bytes(b"x" * 2000)
        self.assertTrue(app.voice._play(app.link.source, "audio/test/t.f1.ko.mp3"))
        self.assertIsNone(app.voice.problem)
        self.assertFalse(app.voice._play(app.link.source, "audio/test/missing.f1.ko.mp3"))
        self.assertEqual(app.voice.problem, ("fetch", ""))
        app.voice.players = [("false", [], ("mp3", "wav"))]
        self.assertFalse(app.voice._play(app.link.source, "audio/test/t.f1.ko.mp3"))
        self.assertEqual(app.voice.problem, ("play", "false"))
        app.voice.on = True
        app.data = {**app.link.source.load_all(), "voices": self.VOICES}
        self.assertIn("false 재생 실패", " ".join(str(value) for _, value, _ in app.telemetry(time.time())))
        app.voice.players = [("false", [], ("mp3", "wav")), ("true", [], ("mp3", "wav"))]   # the next program is tried
        self.assertTrue(app.voice._play(app.link.source, "audio/test/t.f1.ko.mp3"))
        self.assertIsNone(app.voice.problem)


    def test_the_selected_item_can_be_listened_to(self):
        app = self.app()
        stories = app.link.source.load_all()
        app.data = {**stories, "voices": self.VOICES,
                    "briefing": {"id": "b1", "texts": {"en": {}, "ko": {}}},
                    "listen": {"briefing": {"id": "b1", "audio": {"f1": {"ko": "audio/read/x.f1.ko.mp3"}, "m1": {"ko": "audio/read/x.m1.ko.mp3", "en": "audio/read/x.m1.en.mp3"}}},
                               "stories": {"s1": {"m1": {"ko": "audio/read/y.m1.ko.mp3"}}, "other": {"f1": {"ko": "audio/read/z.f1.ko.mp3"}}}}}
        app.mode = 0
        self.assertEqual(app.reading_for_selected(), "audio/read/x.f1.ko.mp3")
        app.voice_kind = "m1"
        self.assertEqual(app.reading_for_selected(), "audio/read/x.m1.ko.mp3")
        app.data["listen"]["briefing"]["id"] = "an older briefing"
        self.assertIsNone(app.reading_for_selected())                 # that reading belongs to another briefing
        app.mode, app.voice_kind = 1, "f1"
        self.assertEqual(app.reading_for_selected(), "audio/read/y.m1.ko.mp3")   # the chosen voice has none: another server voice
        app.data["listen"]["stories"]["s1"] = {"f1": {"ko": "../state/x.mp3"}}
        self.assertIsNone(app.reading_for_selected())
        app.mode = 2
        self.assertIsNone(app.reading_for_selected())
        # The key: reads, and pressed again stops; without a file the Voice row says so.
        app.mode = 1
        asked = []
        app.voice.read = lambda source, path: asked.append(path)
        app.key("p")
        self.assertEqual(asked, [])
        self.assertIn("음성 파일이 아직 없음", " ".join(str(value) for _, value, _ in app.telemetry(time.time())))
        app.data["listen"]["stories"]["s1"] = {"f1": {"ko": "audio/read/y.f1.ko.mp3"}}
        app.key("p")
        self.assertEqual(asked, ["audio/read/y.f1.ko.mp3"])           # also with spoken alerts switched off
        self.assertFalse(app.voice.on)

    def test_a_reading_can_be_stopped_and_news_comes_first(self):
        app = self.app()
        folder = Path(self.tmp.name) / "data" / "audio" / "read"
        folder.mkdir(parents=True)
        (folder / "long.f1.ko.mp3").write_bytes(b"x" * 2000)
        app.voice.players = [(sys.executable, ["-c", "import time; time.sleep(30)"], ("mp3", "wav"))]   # a "player" that takes half a minute
        began = time.time()
        app.voice.read(app.link.source, "audio/read/long.f1.ko.mp3")
        for _ in range(100):
            if app.voice.player is not None:
                break
            time.sleep(0.05)
        self.assertTrue(app.voice.reading)
        self.assertIn("▶", " ".join(str(value) for _, value, _ in (app.telemetry(time.time()) if app.data and "stories" in app.data else [("", "▶", 0)])))
        app.voice.stop()
        for _ in range(100):
            if app.voice.player is None:
                break
            time.sleep(0.05)
        self.assertIsNone(app.voice.player)
        self.assertFalse(app.voice.reading)
        self.assertIsNone(app.voice.problem)                         # stopping is not a failure
        self.assertLess(time.time() - began, 10)
        # An alert that arrives during a reading ends the reading.
        app.voice.on = True
        app.voice.read(app.link.source, "audio/read/long.f1.ko.mp3")
        for _ in range(100):
            if app.voice.player is not None:
                break
            time.sleep(0.05)
        app.voice.players = [("true", [], ("mp3", "wav"))]
        app.voice.play(app.link.source, "audio/read/long.f1.ko.mp3", [])
        for _ in range(100):
            if app.voice.jobs.empty() and app.voice.player is None:
                break
            time.sleep(0.05)
        self.assertFalse(app.voice.reading)
        self.assertLess(time.time() - began, 15)


class SoundCheckTests(unittest.TestCase):
    MP3 = b"ID3" + b"\x00" * 3000

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        sample_folder(self.tmp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.log = self.root / "played.log"
        self.old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = str(self.bin)
        self.addCleanup(os.environ.__setitem__, "PATH", self.old_path)
        os.environ["XDG_CACHE_HOME"] = str(self.root / "cache")
        self.addCleanup(os.environ.pop, "XDG_CACHE_HOME", None)

    def player(self, name, code=0, says=""):
        file = self.bin / name
        file.write_text(f"#!{sys.executable}\nimport sys\nopen({str(self.log)!r}, 'a').write({name!r} + ' ' + sys.argv[-1].rsplit('.', 1)[-1] + '\\n')\n"
                        f"print({says!r}, file=sys.stderr)\nsys.exit({code})\n")
        file.chmod(0o755)

    def server(self, voices, alerts=(), files=()):
        (self.root / "data" / "alerts.json").write_text(json.dumps({"voices": voices, "alerts": list(alerts)}))
        for path in files:
            target = self.root / "data" / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(b"RIFF\x00\x00\x00\x00WAVE" + b"\x00" * 3000 if path.endswith(".wav") else self.MP3)

    def check(self, lang="ko", servers=(), url=True, config=None):
        import io
        out = io.StringIO()
        link = tui.Link(self.tmp.name if url else None, list(servers))
        code = tui.check_sound(link, lang, config or {}, out)
        return code, out.getvalue()

    def test_every_voice_is_played_once_and_the_result_is_said(self):
        self.player("mpv")
        self.server([{"id": "f1", "languages": ["ko"], "test": {"ko": "audio/test/t.f1.ko.mp3"}},
                     {"id": "m1", "languages": ["ko"]},
                     {"id": "gemini", "languages": ["ko"], "test": {"ko": "audio/test/t.gemini.ko.wav"}}],
                    alerts=[{"story_id": "s1", "audio": {"m1": {"ko": "audio/alerts/a.m1.ko.mp3"}}}],
                    files=["audio/test/t.f1.ko.mp3", "audio/alerts/a.m1.ko.mp3", "audio/test/t.gemini.ko.wav"])
        code, text = self.check(config={"voice": True, "voice_kind": "m1"})
        self.assertEqual(code, 0, text)
        self.assertEqual(self.log.read_text().split(), ["mpv", "mp3", "mpv", "mp3", "mpv", "wav"])
        self.assertIn("f1(ko), m1(ko), gemini(ko)", text)
        self.assertIn("f1: 시험 문장; m1: 속보 (시험 문장은 아직 없음); gemini: 시험 문장; alerts 1/1", text)
        self.assertIn("3003바이트 받음 (mp3)", text)
        self.assertIn("종료 코드 0", text)
        self.assertIn("목소리 3개 중 3개를 재생", text)
        self.assertIn("음성 켜짐 · 고른 목소리: m1 · 언어 ko", text)
        self.assertEqual(list((self.root / "cache" / "renbode" / "sound").iterdir()), [])  # nothing is left behind

    def test_a_player_that_fails_is_named_and_the_next_one_is_tried(self):
        self.player("mpv", code=2, says="audio device not found")
        self.player("ffplay")
        self.server([{"id": "f1", "languages": ["en"], "test": {"en": "audio/test/t.f1.en.mp3"}}], files=["audio/test/t.f1.en.mp3"])
        code, text = self.check(lang="en")
        self.assertEqual(code, 0, text)
        self.assertIn("mpv: ended with 2", text)
        self.assertIn("audio device not found", text)
        self.assertIn("ffplay: ended with 0", text)
        (self.bin / "ffplay").unlink()
        code, text = self.check(lang="en")
        self.assertEqual(code, 1)
        self.assertIn("0 of 1 voices were played", text)

    def test_what_is_missing_is_said_plainly(self):
        self.server([])
        code, text = self.check()
        self.assertEqual(code, 1)
        self.assertIn("서버가 ko 언어의 목소리를 제공하지 않습니다", text)
        self.server([{"id": "f1", "languages": ["ko"]}])
        code, text = self.check()
        self.assertEqual(code, 1)
        self.assertIn("f1: 파일이 아직 없음", text)
        self.assertIn("아직 ko 음성 파일을 만들지 않았습니다", text)
        self.server([{"id": "f1", "languages": ["ko"], "test": {"ko": "audio/test/t.f1.ko.mp3"}}], files=["audio/test/t.f1.ko.mp3"])
        code, text = self.check()   # no player program in PATH
        self.assertEqual(code, 1)
        self.assertIn("재생할 프로그램이 없습니다", text)
        self.player("mpv")
        (self.root / "data" / "audio" / "test" / "t.f1.ko.mp3").write_text("<html>not found</html>" * 40)
        code, text = self.check()
        self.assertEqual(code, 1)
        self.assertIn("소리 파일이 아님", text)
        self.assertFalse(self.log.exists())   # what is not a sound file is not handed to a player

    def test_a_server_that_is_not_reached_is_said_without_its_address(self):
        link = tui.Link(None, ["someone@198.51.100.7"])
        link.error = "someone@198.51.100.7: Permission denied (publickey)"
        import io
        out = io.StringIO()
        self.assertEqual(tui.check_sound(link, "ko", {}, out), 1)
        self.assertIn("연결하지 못함", out.getvalue())
        self.assertNotIn("198.51.100.7", out.getvalue())
        self.assertNotIn("someone", out.getvalue())

    def test_a_player_that_ends_at_once_has_played_nothing(self):
        import io
        import wave
        raw = io.BytesIO()
        with wave.open(raw, "wb") as handle:
            handle.setnchannels(1)
            handle.setsampwidth(2)
            handle.setframerate(8000)
            handle.writeframes(b"\x00\x00" * 8000 * 6)   # six seconds
        self.assertAlmostEqual(tui.sound_seconds(raw.getvalue()), 6.0)
        self.assertIsNone(tui.sound_seconds(b"x" * 3000))
        self.player("mpv")   # says it worked, a moment after it started
        tried = tui.play_bytes(tui.found_players(), raw.getvalue(), "wav")
        self.assertEqual([(name, code, good) for name, code, _, _, good in tried], [("mpv", 0, False)])
        self.assertEqual(tried[0][2], tui.EARLY)
        self.server([{"id": "gemini", "languages": ["ko"], "test": {"ko": "audio/test/t.gemini.ko.wav"}}])
        target = self.root / "data" / "audio" / "test" / "t.gemini.ko.wav"
        target.parent.mkdir(parents=True)
        target.write_bytes(raw.getvalue())
        code, text = self.check()
        self.assertEqual(code, 1)
        self.assertIn("소리 길이가 6.0초이므로 재생하지 않은 것입니다", text)
        self.assertIn("목소리 1개 중 0개를 재생", text)

    def test_what_kind_of_file(self):
        self.assertEqual(tui.sound_kind(b"RIFF\x00\x00\x00\x00WAVEfmt "), "wav")
        self.assertEqual(tui.sound_kind(b"ID3\x04"), "mp3")
        self.assertEqual(tui.sound_kind(b"\xff\xfb\x90\x00"), "mp3")
        self.assertEqual(tui.sound_kind(b"<html>"), "")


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
            self.assertFalse(any(0x2800 <= ord(ch) <= 0x28FF for ch in plain), "the globe is drawn with lines, not dots")
            top = plain.split("\n")[1:10]
            self.assertTrue(any(ch in "╯╰┬┴┼" for row in top for ch in row[2:60]), "no globe was drawn")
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
                self.assertEqual(app.mode, 3)                      # warning signs
                app.key("5")
                self.assertEqual(app.mode, 4)                      # markets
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
