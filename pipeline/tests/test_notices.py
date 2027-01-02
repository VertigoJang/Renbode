# SPDX-License-Identifier: AGPL-3.0-only
"""Spoken notices: a conflict that rose a level, a government's step, a market figure that moved far."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["RENBODE_SOCIAL_FILE"] = os.devnull

from renbode_pipeline import notices, speech
from renbode_pipeline.config import LANGUAGES, Settings
from renbode_pipeline.run import State, publish_notices

NOW = datetime(2027, 1, 2, 6, 0, tzinfo=timezone.utc)


def conflict(level, ident="sudan"):
    return {"id": ident, "names": {"en": "Sudan", "ko": "수단"}, "countries": ["SD"], "areas": ["SD"], "intensity": {"level": level}}


class NoticeTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = State(self.root / "state")

    def test_a_conflict_that_rises_a_level_is_said_once_in_every_language(self):
        seen = {}
        self.assertEqual(notices.intensity_rises([conflict(3)], seen, NOW), [])           # the first look is the starting point
        self.assertEqual(notices.intensity_rises([conflict(3)], seen, NOW), [])           # unchanged
        made = notices.intensity_rises([conflict(4)], seen, NOW)
        self.assertEqual(len(made), 1)
        notice = made[0]
        self.assertEqual((notice["kind"], notice["countries"], notice["outlets"]), ("intensity", ["SD"], 0))
        self.assertTrue(notice["story_id"].startswith("notice-intensity-"))
        self.assertEqual(notice["title"], "Sudan: intensity has risen to level 4, Severe.")
        self.assertEqual(notice["titles"]["ko"], "수단의 분쟁 강도가 4단계 극심까지 올라갔습니다.")
        self.assertEqual(set(notice["titles"]) | {"en"}, set(LANGUAGES))
        self.assertEqual(notices.intensity_rises([conflict(2)], seen, NOW), [])           # falling is not said
        self.assertEqual(notices.intensity_rises([conflict(1, "other")], seen, NOW), [])  # new, and level 1 is never said
        self.assertEqual(seen, {"other": 1})                                              # a conflict that left the list is forgotten

    def test_a_governments_step_and_a_top_level_warning_are_said(self):
        governments = {"us": {"names": {"en": "United States", "ko": "미국"}}}
        names = {"en": "Sudan", "ko": "수단"}
        events = [{"gov": "us", "code": "SD", "kind": "flag", "flag": "ordered_departure", "names": names},
                  {"gov": "us", "code": "SD", "kind": "raised", "from": 2, "to": 3, "names": names},
                  {"gov": "us", "code": "SD", "kind": "raised", "from": 1, "to": 2, "names": names},
                  {"gov": "us", "code": "SD", "kind": "lowered", "from": 3, "to": 2, "names": names}]
        made = notices.sign_events(events, governments, NOW)
        self.assertEqual([item["titles"]["ko"] for item in made], ["미국, 수단에 대해: 인원 철수 명령.", "미국 정부가 수단 여행경보를 3단계 중 3단계로 올렸습니다."])
        self.assertTrue(all(item["kind"] == "sign" and item["countries"] == ["SD"] for item in made))

    def test_only_far_moves_of_a_market_figure_are_said(self):
        items = [{"id": "VIXCLS", "group": "volatility", "name": "VIX", "change": 18.04, "date": "2026-12-31"},
                 {"id": "VIXCLS2", "group": "volatility", "name": "x", "change": 40.0, "date": "2026-12-31"},   # no threshold known: silent
                 {"id": "RBRTE", "group": "energy", "name": "Brent", "change": -5.5, "date": "2026-12-31"},
                 {"id": "SP500", "group": "indices", "name": "S&P 500", "change": -2.4, "date": "2026-12-31"},
                 {"id": "USDKRW", "group": "fx", "name": "USD/KRW", "change": None, "date": "2026-12-31"}]
        made = notices.market_moves(items, NOW)
        self.assertEqual([item["title"] for item in made], ["VIX rose 18.0 percent in a day.", "Brent fell 5.5 percent in a day."])
        self.assertEqual(made[1]["titles"]["ko"], "Brent, 하루 사이 5.5퍼센트 하락.")

    def test_a_notice_is_spoken_as_a_notice_and_never_twice(self):
        made = notices.market_moves([{"id": "GOLD", "group": "energy", "name": "Gold", "change": 3.2, "date": "2026-12-31"}], NOW)
        self.assertEqual(speech.alert_text(made[0], "ko"), "안내. Gold, 하루 사이 3.2퍼센트 상승.")
        self.assertEqual(speech.alert_text(made[0], "en"), "Notice. Gold rose 3.2 percent in a day.")   # no "breaking", nothing about outlets
        self.assertEqual(len(notices.remember(self.state, made, NOW)), 1)
        self.assertEqual(len(notices.remember(self.state, made, NOW + timedelta(hours=1))), 1)           # still listed, not doubled
        later = NOW + timedelta(hours=notices.KEEP_HOURS + 1)
        self.assertEqual(notices.remember(self.state, made, later), [])                                  # gone from the list, and not made again

    def test_notices_from_other_stages_join_the_breaking_reports(self):
        out = self.root / "data"
        out.mkdir()
        report = {"story_id": "abc", "title": "A report", "titles": {}, "time": (NOW - timedelta(minutes=5)).isoformat(), "credibility": 80, "countries": [], "outlets": 3}
        (out / "alerts.json").write_text(json.dumps({"generated_at": "x", "voices": [], "alerts": [report, {"story_id": "notice-old", "kind": "market", "title": "old", "titles": {}, "time": "2026-01-01T00:00:00+00:00"}]}))
        settings = Settings(out_dir=out, tts_file=self.root / "no-voices.json")
        made = notices.market_moves([{"id": "GOLD", "group": "energy", "name": "Gold", "change": 3.2, "date": "2026-12-31"}], NOW)
        self.assertEqual(publish_notices(settings, self.state, NOW, made), 1)
        alerts = json.loads((out / "alerts.json").read_text())["alerts"]
        self.assertEqual([alert["story_id"] for alert in alerts], [made[0]["story_id"], "abc"])          # newest first; the stale notice is gone
        self.assertEqual(publish_notices(settings, self.state, NOW, made), 0)
        self.assertEqual(len(json.loads((out / "alerts.json").read_text())["alerts"]), 2)
        self.assertEqual(publish_notices(settings, self.state, NOW, []), 0)


if __name__ == "__main__":
    unittest.main()
