# SPDX-License-Identifier: AGPL-3.0-only
"""Travel advice of four governments. Offline: the small files in tests/fixtures/advisories."""
import json
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["RENBODE_SOCIAL_FILE"] = os.devnull

from renbode_pipeline import advisories
from renbode_pipeline.config import Settings
from renbode_pipeline.run import State, main, stage_advisories

NOW = datetime(2026, 12, 31, 3, 0, tzinfo=timezone.utc)
FIXTURES = Path(__file__).parent / "fixtures"


class AdvisoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.fixtures = self.root / "fixtures"
        shutil.copytree(FIXTURES / "advisories", self.fixtures / "advisories")
        self.state = State(self.root / "state")

    def run_stage(self, now=NOW, **more):
        report = stage_advisories(Settings(out_dir=self.root / "data"), self.fixtures, now, self.state, **more)
        return report, json.loads((self.root / "data" / "advisories.json").read_text())

    def test_levels_come_to_one_scale_and_steps_about_staff_are_read_from_the_text(self):
        report, doc = self.run_stage()
        self.assertEqual((report["governments"], report["errors"]), ({"us": 4, "gb": 3, "de": 3, "ca": 4}, {}))   # "Atlantis" is no country
        rows = {row["code"]: row for row in doc["countries"]}
        self.assertEqual(list(rows), ["SD", "IL"])                                   # strongest first; Iceland and Mongolia are not listed
        sudan = rows["SD"]["levels"]
        self.assertEqual((sudan["us"]["level"], sudan["us"]["flags"]), (3, ["ordered_departure", "embassy_closed"]))   # US level 4 of 4
        self.assertEqual((sudan["gb"]["level"], sudan["gb"]["partial"]), (3, True))  # "all travel to parts" outranks "essential only, whole country"
        self.assertEqual(sudan["gb"]["flags"], ["embassy_closed"])                   # not the staff withdrawn in a note of 2019
        self.assertEqual((sudan["de"]["level"], sudan["ca"]["level"]), (3, 3))
        self.assertEqual(rows["SD"]["score"], (3 + 3 + 1) + (2 + 1) + 3 + 3)        # the British level holds for parts: one step lower
        israel = rows["IL"]["levels"]
        self.assertEqual((israel["us"]["level"], israel["us"]["flags"]), (2, ["authorized_departure"]))
        self.assertEqual((israel["gb"]["flags"], israel["de"]["partial"]), (["leave_now"], True))
        self.assertEqual(rows["SD"]["names"]["ko"], "수단")
        self.assertEqual(doc["governments"]["us"]["names"]["ko"], "미국")
        self.assertTrue(sudan["us"]["updated"].startswith("2026-12-28"))
        self.assertEqual(doc["events"], [])                                          # the first look is the starting point, not a change

    def test_a_change_is_written_down_once_with_its_time(self):
        self.run_stage()
        us = self.fixtures / "advisories" / "us.xml"
        us.write_text(us.read_text().replace("Mongolia - Level 2", "Mongolia - Level 4").replace(
            "Exercise increased caution in Mongolia.", "Do not travel. The Department ordered the departure of non-emergency employees."))
        later = NOW + timedelta(minutes=30)
        report, doc = self.run_stage(later)
        kinds = [(e["gov"], e["code"], e["kind"], e.get("from"), e.get("to"), e.get("flag")) for e in doc["events"]]
        self.assertEqual(sorted(kinds, key=str), sorted([("us", "MN", "raised", 1, 3, None), ("us", "MN", "flag", None, None, "ordered_departure")], key=str))
        self.assertEqual({e["time"] for e in doc["events"]}, {later.isoformat()})
        self.assertEqual(doc["events"][0]["names"]["ko"], "몽골국")
        self.assertIn("MN", [row["code"] for row in doc["countries"]])               # one government at the top level is enough to be listed
        _, doc = self.run_stage(later + timedelta(minutes=30))
        self.assertEqual(len(doc["events"]), 2)                                      # nothing new: not written again
        _, doc = self.run_stage(later + timedelta(days=advisories.EVENT_DAYS + 1))
        self.assertEqual(doc["events"], [])                                          # old changes drop out

    def test_a_government_that_does_not_answer_keeps_what_it_said_and_no_error_text_is_published(self):
        self.run_stage()
        (self.fixtures / "advisories" / "de.json").write_text("<html>Service unavailable /srv/secret/path</html>")
        (self.fixtures / "advisories" / "us.xml").unlink()
        report, doc = self.run_stage(NOW + timedelta(minutes=30))
        self.assertEqual(sorted(report["errors"]), ["de", "us"])
        self.assertEqual((doc["governments"]["de"].get("error"), doc["governments"]["gb"].get("error")), (True, None))
        self.assertEqual(doc["countries"][0]["levels"]["de"]["level"], 3)            # Sudan still carries Germany's last word
        public = (self.root / "data" / "advisories.json").read_text()
        self.assertNotIn("secret", public)
        self.assertNotIn("Error", public)
        self.assertEqual(doc["events"], [])                                          # silence is not a change

    def test_british_pages_are_read_when_changed_and_otherwise_a_few_per_run(self):
        asked = []

        def fetch(url):
            asked.append(url.rsplit("/", 1)[-1])
            files = {advisories.US_FEED: "us.xml", advisories.DE_LIST: "de.json", advisories.CA_LIST: "ca.json", advisories.GB_INDEX: "gb-index.json", advisories.GB_ATOM: "gb.atom"}
            return (self.fixtures / "advisories" / (files.get(url) or "gb-" + url.rsplit("/", 1)[-1] + ".json")).read_bytes()

        self.run_stage(fetch=fetch)
        self.assertEqual(asked.count("sudan"), 1)                                    # changed lately: read first, once
        self.assertEqual(asked.count("foreign-travel-advice"), 1)                    # the list of pages
        asked.clear()
        self.run_stage(NOW + timedelta(minutes=30), fetch=fetch)
        self.assertNotIn("foreign-travel-advice", asked)                             # the list of pages is read once a day
        self.assertEqual(sorted(a for a in asked if a in ("sudan", "iceland", "israel")), ["iceland", "israel", "sudan"])  # the turn goes round

    def test_dates_scores_and_refusals(self):
        self.assertEqual(advisories._iso("Mon, 28 Dec 2026"), "2026-12-28T00:00:00+00:00")
        self.assertEqual(advisories._iso(1798600000)[:4], "2026")
        self.assertIsNone(advisories._iso("nonsense"))
        self.assertEqual(advisories.score({"us": {"level": 3, "flags": ["ordered_departure"]}, "ca": {"level": 1, "flags": []}}), 7)
        with self.assertRaisesRegex(ValueError, "DOCTYPE"):
            advisories.parse_us(b"<?xml version='1.0'?><!DOCTYPE rss [<!ENTITY a 'b'>]><rss/>", lambda name: "SD")
        with self.assertRaises(ValueError):
            advisories.parse_de(b'{"response": {}}')
        for text, flag in (("The Department of State ordered non-emergency U.S. government employees and family members to leave Saudi Arabia", "ordered_departure"),
                           ("We urge U.S. citizens in Afghanistan to leave immediately.", "leave_now"),
                           ("All U.S. consulates in Russia have suspended operations, including consular services.", "embassy_closed")):
            self.assertIn(flag, advisories._flags(advisories._US_FLAGS, text), text)
        self.assertEqual(advisories._flags(advisories._US_FLAGS, "Exercise increased caution due to crime."), [])

    def test_the_stage_runs_from_the_command_line_and_all_includes_it(self):
        out = self.root / "cli"
        self.assertEqual(main(["advisories", "--out", str(out), "--fixtures", str(self.fixtures)]), 0)
        self.assertTrue((out / "advisories.json").is_file())
        self.assertEqual(main(["all", "--out", str(out), "--fixtures", str(FIXTURES), "--sample"]), 0)
        self.assertEqual(len(json.loads((out / "advisories.json").read_text())["countries"]), 2)


if __name__ == "__main__":
    unittest.main()
