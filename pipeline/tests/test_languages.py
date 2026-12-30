# SPDX-License-Identifier: AGPL-3.0-only
"""Feeds whose headlines are not in English (lang in feeds.json)."""
import os
import unittest
from datetime import datetime, timezone
from pathlib import Path

os.environ["RENBODE_SOCIAL_FILE"] = os.devnull

from renbode_pipeline import speech, titles
from renbode_pipeline.config import LANGUAGES, Settings
from renbode_pipeline.run import pick_lead

NOW = datetime(2026, 12, 31, 3, 0, tzinfo=timezone.utc)
AI = dict(out_dir=Path("."), llm_base_url="http://127.0.0.1:9", llm_api_key="k", llm_model="m")


class LanguageTests(unittest.TestCase):
    def test_a_korean_headline_is_put_into_english_and_not_into_korean(self):
        asked = []

        def chat(settings, system, user, **_):
            languages = user.split("\n")[0].removeprefix("Languages: ").split(", ")
            asked.append(languages)
            count = len(user.split("Headlines:\n")[1].split("\n"))
            return {"items": [{"n": n, **{code: f"{code} {n}" for code in languages}} for n in range(1, count + 1)]}
        stories = [{"title": "북한, 동해상으로 탄도미사일 발사", "lang": "ko", "updated": "2026-12-31T02:00:00+00:00", "priority": "high"},
                   {"title": "Explosions reported in the capital", "updated": "2026-12-31T01:00:00+00:00", "priority": "high"}]
        report = titles.translate(Settings(**AI), stories, {}, {}, NOW, chat=chat)
        self.assertEqual((report["translated"], report["calls"]), (2, 2))            # one call per language of origin
        self.assertEqual(asked[0], [code for code in LANGUAGES if code != "ko"])
        self.assertEqual(asked[1], [code for code in LANGUAGES if code != "en"])
        self.assertIn("en", stories[0]["titles"])
        self.assertNotIn("ko", stories[0]["titles"])
        self.assertNotIn("en", stories[1]["titles"])

    def test_an_answer_without_the_english_version_is_not_kept(self):
        def chat(settings, system, user, **_):
            return {"items": [{"n": 1, **{code: "x" for code in LANGUAGES if code not in ("ko", "en")}}]}
        stories = [{"title": "북한 관련 속보", "lang": "ko", "updated": "", "priority": "low"}]
        report = titles.translate(Settings(**AI), stories, {}, {}, NOW, chat=chat)
        self.assertEqual((report["translated"], report["waiting"]), (0, 1))

    def test_an_english_headline_names_a_story_that_has_one(self):
        sources = {"ko": {"id": "ko", "tier": 1, "type": "wire", "lang": "ko"}, "en": {"id": "en", "tier": 3, "type": "independent"}}
        members = [{"id": "a", "source_id": "ko", "title": "북한, 탄도미사일 발사", "published": "2026-12-31T02:00:00+00:00"},
                   {"id": "b", "source_id": "en", "title": "North Korea fires ballistic missile", "published": "2026-12-31T02:10:00+00:00"}]
        self.assertEqual(pick_lead(members, sources)["id"], "b")
        self.assertEqual(pick_lead(members[:1], sources)["id"], "a")                  # alone, it keeps its own headline

    def test_speech_reads_the_publishers_words_in_their_language_and_a_translation_elsewhere(self):
        item = {"title": "북한, 탄도미사일 발사", "lang": "ko", "titles": {"en": "North Korea fires a ballistic missile"}}
        self.assertIn("북한, 탄도미사일 발사", speech._headline(item, "ko", 1))
        self.assertIn("North Korea fires a ballistic missile", speech._headline(item, "en", 1))
        self.assertIsNone(speech._headline(item, "de", 1))                            # not translated yet: nothing is read


if __name__ == "__main__":
    unittest.main()
