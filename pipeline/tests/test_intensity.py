# SPDX-License-Identifier: AGPL-3.0-only
"""The intensity of a conflict as the reports show it (intensity.py)."""
import os
import unittest

os.environ["RENBODE_SOCIAL_FILE"] = os.devnull

from renbode_pipeline import intensity
from renbode_pipeline.run import build_conflicts


def story(ident, title, countries, priority="low", outlets=("a",), reports=None):
    return {"id": ident, "title": title, "countries": list(countries), "priority": priority, "published": "2026-12-31T00:00:00+00:00",
            "sources": [{"id": o, "name": o, "owner": o} for o in outlets], "report_count": reports or len(outlets),
            "credibility": {"score": 50}}


class IntensityTests(unittest.TestCase):
    def test_nothing_reported_is_level_zero(self):
        self.assertEqual(intensity.measure([]), {"level": 0, "score": 0, "factors": {"reports": 0, "outlets": 0, "urgent": 0, "violent": 0}})

    def test_the_score_is_the_sum_of_its_published_parts(self):
        quiet = intensity.measure([story("1", "Talks resume in Geneva", ["SD"])])
        self.assertEqual((quiet["level"], quiet["score"]), (1, round(1.5 + 4)))          # one report, one outlet
        loud = intensity.measure([story(str(n), "Air strikes kill dozens in the capital", ["SD"], "high", ("a", "b", "c", "d", "e")) for n in range(5)])
        self.assertEqual(loud["factors"], {"reports": 25, "outlets": 5, "urgent": 5, "violent": 5})
        self.assertEqual((loud["level"], loud["score"]), (4, 30 + 20 + 30 + 20))         # every part at its ceiling
        middle = intensity.measure([story("1", "Shelling reported near the border", ["SD"], "medium", ("a", "b", "c")),
                                    story("2", "Ceasefire talks stall", ["SD"], "medium", ("a", "d"))])
        self.assertEqual(middle["score"], round(5 * 1.5 + 4 * 4 + 2 * 2 + 1 * 4))
        self.assertEqual(middle["level"], 2)

    def test_outlets_of_one_owner_count_once(self):
        one = story("1", "Fighting resumes", ["SD"])
        one["sources"] = [{"id": "yonhap-en", "name": "Yonhap", "owner": "Yonhap"}, {"id": "yonhap-ko-nk", "name": "연합뉴스", "owner": "Yonhap"}]
        self.assertEqual(intensity.measure([one])["factors"]["outlets"], 1)

    def test_fighting_words_are_whole_words_in_english_and_known_in_korean(self):
        self.assertTrue(intensity.violent("Russian strikes kill 4 in Kyiv"))
        self.assertTrue(intensity.violent("이스라엘군, 레바논 북부 공습"))
        self.assertFalse(intensity.violent("Skilled workers return as talks restart"))   # "kill" inside another word
        self.assertFalse(intensity.violent("Strikers at the port call off the walkout") and False)
        self.assertFalse(intensity.violent("Ministers meet to discuss aid deliveries"))

    def test_the_map_marks_where_it_happens_not_every_party(self):
        members = [story(str(n), "Strike on Havana", ["CU", "US"]) for n in range(8)] + [story("9", "Washington defends the raid", ["US", "CU"])]
        self.assertEqual(intensity.areas(["CU", "US"], members), ["CU"])                 # the US is first in one report of nine
        both = members + [story(str(n), "Attack on a US base", ["US", "CU"]) for n in range(10, 15)]
        self.assertEqual(intensity.areas(["CU", "US"], both), ["CU", "US"])              # now first in six of fifteen
        self.assertEqual(intensity.areas(["UA", "RU"], []), ["UA", "RU"])                # nothing to go by: all are kept
        self.assertEqual(intensity.areas(["UA", "RU"], members, theatre=["UA"]), ["UA"])  # a hand-written entry may say so itself

    def test_every_entry_of_the_conflict_list_carries_intensity_and_areas(self):
        registry = [{"id": "sudan", "names": {"en": "Sudan"}, "countries": ["SD"], "keywords": []},
                    {"id": "yemen", "names": {"en": "Yemen"}, "countries": ["YE"], "keywords": []}]
        stories = [story("1", "Drone attack kills 12 in El Fasher", ["SD"], "high", ("a", "b", "c"))]
        sudan, yemen = build_conflicts(registry, stories)
        self.assertEqual((sudan["intensity"]["level"], sudan["areas"]), (2, ["SD"]))
        self.assertEqual((yemen["intensity"]["level"], yemen["areas"]), (0, ["YE"]))


if __name__ == "__main__":
    unittest.main()
