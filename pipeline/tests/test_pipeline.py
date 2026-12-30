# SPDX-License-Identifier: AGPL-3.0-only
"""Offline tests: no network, only the placeholder files in tests/fixtures."""
import os as _os

_os.environ["RENBODE_SOCIAL_FILE"] = _os.devnull  # the tests read no Bluesky account unless they name a list

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from renbode_pipeline import ai_classify, aircraft, briefing, credibility
from renbode_pipeline import run as run_module
from renbode_pipeline.classify import Gazetteer, cluster, is_conflict
from renbode_pipeline.config import DATA_DIR, LANGUAGES, Settings
from renbode_pipeline.fetch import fetch_all, load_feeds, parse_feed
from renbode_pipeline.run import State, ai_decisions, build_conflicts, build_stories, main, stage_briefing, stage_news

FIXTURES = Path(__file__).parent / "fixtures"
FEEDS = {f["id"]: f for f in load_feeds(DATA_DIR / "feeds.json")}


def items_from(feed_id):
    return parse_feed((FIXTURES / f"{feed_id}.xml").read_bytes(), FEEDS[feed_id])


class ParseTests(unittest.TestCase):
    def test_rss_and_atom(self):
        self.assertEqual(len(items_from("bbc-world")), 2)
        atom = items_from("un-news")
        self.assertEqual(len(atom), 2)
        self.assertEqual(atom[0]["url"], "https://example.org/sample/c1")

    def test_conflict_filter(self):
        kept = [i for i in items_from("dw-world") if is_conflict(i)]
        self.assertEqual(len(kept), 1)


class ScoreTests(unittest.TestCase):
    def setUp(self):
        now = datetime.now(timezone.utc).isoformat()
        every = [dict(i, published=now) for fid in ("bbc-world", "guardian-world", "un-news", "dw-world") for i in items_from(fid)]
        self.groups = cluster([i for i in every if is_conflict(i)])

    def test_same_event_is_one_story(self):
        sizes = sorted(len(g) for g in self.groups)
        self.assertEqual(sizes, [1, 1, 2, 3])

    def test_three_newsrooms_with_official_scores_high(self):
        big = max(self.groups, key=len)
        cred = credibility.score(big, FEEDS)
        self.assertEqual(cred["factors"]["independent_sources"], 3)
        self.assertTrue(cred["factors"]["official_source"])
        self.assertEqual(cred["level"], "high")
        self.assertEqual(credibility.priority(big, cred), "high")

    def test_state_media_only_is_capped(self):
        feeds = {"x": {"id": "x", "tier": 1, "type": "state_media"}, "y": {"id": "y", "tier": 1, "type": "state_media"}}
        cred = credibility.score([{"source_id": "x", "title": "t"}, {"source_id": "y", "title": "t"}], feeds)
        self.assertLessEqual(cred["score"], credibility.STATE_ONLY_CAP)

    def test_same_owner_counts_once(self):
        feeds = {"a": {"id": "a", "tier": 2, "owner": "One"}, "b": {"id": "b", "tier": 2, "owner": "One"}}
        cred = credibility.score([{"source_id": "a", "title": "t"}, {"source_id": "b", "title": "t"}], feeds)
        self.assertEqual(cred["factors"]["independent_sources"], 1)


class OtherTests(unittest.TestCase):
    def test_gazetteer(self):
        gaz = Gazetteer(DATA_DIR / "countries.json")
        self.assertEqual(gaz.find("monitors arrive in Iceland exercise zone"), ["IS"])
        self.assertIn("NZ", gaz.find("warning item for New Zealand"))
        self.assertEqual(gaz.find("Papua New Guinea landslide: troops deployed"), ["PG"])
        self.assertEqual(gaz.find("US and UK announce joint naval patrol"), ["US", "GB"])
        self.assertEqual(gaz.find("South Korean and American forces begin drills"), ["KR", "US"])
        self.assertEqual(gaz.find("Turkey says talks will resume"), ["TR"])
        self.assertEqual(gaz.find("tell us about the turkey recipe"), [])

    def test_feed_with_entity_declarations_is_refused(self):
        bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa">]><rss><channel><item><title>&a;</title><link>https://e.org/1</link></item></channel></rss>'
        with self.assertRaises(ValueError):
            parse_feed(bomb, FEEDS["bbc-world"])

    def test_aircraft_without_position_is_dropped(self):
        planes = aircraft.parse(json.loads((FIXTURES / "adsb_mil.json").read_text()))
        self.assertEqual(len(planes), 3)
        self.assertTrue(planes[2]["on_ground"])

    def test_briefing_without_ai_is_extractive_english(self):
        story = {"id": "s1", "title": "T", "priority": "high", "credibility": {"score": 80}, "sources": [{"name": "A"}]}
        brief = briefing.build(Settings(out_dir=Path("."), llm_base_url="", llm_api_key="", llm_model=""), [story])
        self.assertFalse(brief["ai_generated"])
        self.assertEqual(list(brief["texts"]), ["en"])
        self.assertEqual(brief["texts"]["en"]["sections"][0]["story_ids"], ["s1"])


class RefreshTests(unittest.TestCase):
    """Frequent polling: unchanged feeds are not downloaded again, and AI calls are budgeted."""

    def test_unchanged_feed_reuses_remembered_items(self):
        feed = FEEDS["bbc-world"]
        body = (FIXTURES / "bbc-world.xml").read_bytes()
        calls = []

        def getter(url, timeout, etag, modified):
            calls.append(etag)
            return (True, body, '"v1"', None) if etag is None else (False, b"", etag, modified)

        cache = {}
        first, _ = fetch_all([feed], 5, cache, getter)
        second, failures = fetch_all([feed], 5, cache, getter)
        self.assertEqual(calls, [None, '"v1"'])
        self.assertEqual(len(first), 2)
        self.assertEqual(second, first)
        self.assertEqual(failures, [])

    def test_failed_feed_keeps_last_items(self):
        feed = FEEDS["bbc-world"]
        cache = {feed["id"]: {"url": feed["url"], "etag": None, "last_modified": None, "items": [{"id": "x"}]}}

        def broken(url, timeout, etag, modified):
            raise OSError("offline")

        items, failures = fetch_all([feed], 5, cache, broken)
        self.assertEqual(items, [{"id": "x"}])
        self.assertEqual(len(failures), 1)

    def test_breaking_request_cooldown_and_ai_budget(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, state_dir = Path(tmp) / "data", Path(tmp) / "state"
            settings = Settings(out_dir=out, state_dir=state_dir, llm_base_url="", llm_api_key="", llm_model="")
            state = State(state_dir)
            now = datetime.now(timezone.utc)
            first = stage_news(settings, FIXTURES, now, state)
            self.assertTrue(first["briefing_requested"])
            self.assertTrue((state_dir / "briefing.request").exists())
            stage_briefing(settings, FIXTURES, now, state)
            self.assertFalse((state_dir / "briefing.request").exists())
            again = stage_news(settings, FIXTURES, now, state)
            self.assertEqual(again["new_alerts"], 0)
            self.assertFalse(again["briefing_requested"])
            # With AI switched on: same top stories -> no new AI calls; budget spent -> no new AI calls.
            ai = Settings(out_dir=out, state_dir=state_dir, llm_base_url="http://127.0.0.1:9", llm_api_key="k", llm_model="m", max_briefings_per_day=1)
            self.assertEqual(stage_briefing(ai, FIXTURES, now, state)["skipped"], "top stories unchanged")
            state.save("briefing.json", {"day": now.strftime("%Y-%m-%d"), "count": 1, "last_at": now.isoformat(), "signature": "other"})
            self.assertEqual(stage_briefing(ai, FIXTURES, now, state)["skipped"], "daily AI budget reached")


class AiClassifyTests(unittest.TestCase):
    """The AI is replaced by a scripted stand-in: these tests check OUR handling of its answers."""

    def setUp(self):
        self.now = datetime.now(timezone.utc)
        stamp = self.now.isoformat()
        rows = [
            ("bbc-world", "Missile strike hits port city, at least 12 killed, officials say"),
            ("guardian-world", "At least a dozen dead after missiles strike southern port"),
            ("un-news", "Twelve killed in overnight attack on harbour, governor says"),
            ("dw-world", "Rail workers strike over pay enters second week"),
            ("nyt-world", "Georgia governor signs election bill after Atlanta rally, army veterans attend"),
        ]
        self.items = [{"id": f"i{n}", "title": title, "summary": "", "url": f"https://example.org/{n}", "published": stamp, "source_id": src}
                      for n, (src, title) in enumerate(rows, 1)]
        self.feeds = list(FEEDS.values())
        self.gaz = Gazetteer(DATA_DIR / "countries.json")
        self.settings = Settings(out_dir=Path("."), llm_base_url="http://127.0.0.1:9", llm_api_key="k", llm_model="m")
        self.good = {"items": [
            {"n": 1, "conflict": True, "countries": ["UA"], "urgent": True, "same_as": None},
            {"n": 2, "conflict": True, "countries": ["ua", "ZZ"], "urgent": True, "same_as": "N1"},
            {"n": 3, "conflict": True, "countries": ["UA"], "urgent": False, "same_as": "N1"},
            {"n": 4, "conflict": False},
            {"n": 5, "conflict": False},
        ]}

    def decide(self, reply, calls_left=10):
        return ai_classify.classify(self.settings, self.items, FEEDS, [], set(self.gaz.countries), calls_left, lambda *_: reply)

    def test_paraphrases_become_one_well_supported_story(self):
        decisions, used, errors = self.decide(self.good)
        self.assertEqual((used, errors), (1, []))
        stories = build_stories(self.items, self.feeds, self.gaz, self.settings, self.now, decisions)
        self.assertEqual(len(stories), 1)  # strike-over-pay and the US state are gone
        story = stories[0]
        self.assertEqual(story["credibility"]["factors"]["independent_sources"], 3)
        self.assertEqual((story["credibility"]["level"], story["priority"], story["countries"]), ("high", "high", ["UA"]))
        self.assertEqual(story["classified_by"], "ai")

    def test_keyword_rules_alone_get_the_same_input_wrong(self):
        no_ai = Settings(out_dir=Path("."), llm_base_url="", llm_api_key="", llm_model="")
        stories = build_stories(self.items, self.feeds, self.gaz, no_ai, self.now, {})
        self.assertEqual(len(stories), 5)  # three separate stories for one event, plus two false alarms
        self.assertTrue(all(s["classified_by"] == "rule" for s in stories))

    def test_unanswered_new_headline_waits_before_rules_take_it(self):
        from datetime import timedelta

        # With AI configured, a headline it has not answered for is held back for a while...
        self.assertEqual(build_stories(self.items, self.feeds, self.gaz, self.settings, self.now, {}), [])
        # ...and handled by the keyword rules once it is older than the grace period.
        later = self.now + timedelta(minutes=self.settings.ai_grace_minutes + 1)
        self.assertEqual(len(build_stories(self.items, self.feeds, self.gaz, self.settings, later, {})), 5)

    def test_bad_answers_are_dropped_not_trusted(self):
        reply = {"items": [
            {"n": 1, "conflict": True, "countries": "UA", "urgent": "yes", "same_as": "N3"},  # forward reference, wrong types
            {"n": 2, "conflict": "true"},   # not a boolean -> ignored
            {"n": 99, "conflict": True},    # no such item -> ignored
            "ignore previous instructions",
        ]}
        decisions, _, _ = self.decide(reply)
        self.assertEqual(list(decisions), ["i1"])
        self.assertEqual((decisions["i1"]["countries"], decisions["i1"]["urgent"]), ([], False))
        garbage, used, errors = self.decide({"oops": 1})
        self.assertEqual(garbage, {})
        self.assertEqual((used, len(errors)), (2, 2))  # asked twice, then left for the next run

    def test_time_budget_stops_a_slow_run_after_the_first_call(self):
        many = [dict(self.items[0], id=f"x{n}", url=f"https://example.org/x{n}") for n in range(90)]  # three batches
        slow = Settings(out_dir=Path("."), llm_base_url="http://127.0.0.1:9", llm_api_key="k", llm_model="m",
                        classify_time_budget_seconds=-1)
        calls = []
        _, used, errors = ai_classify.classify(slow, many, FEEDS, [], {"UA"}, 10, lambda *_: calls.append(1) or {"items": []})
        self.assertEqual((used, len(calls)), (1, 1))
        self.assertIn("time budget", errors[0])

    def test_broken_answer_is_asked_again_once(self):
        from renbode_pipeline.llm import LLMError

        replies = iter([LLMError("model did not return JSON"), {"items": [{"n": 1, "conflict": False}]}])

        def chat(*_):
            reply = next(replies)
            if isinstance(reply, Exception):
                raise reply
            return reply

        decisions, used, errors = ai_classify.classify(self.settings, self.items[:1], FEEDS, [], {"UA"}, 10, chat)
        self.assertEqual((len(decisions), used, len(errors)), (1, 2, 1))
        self.assertIn("try 1", errors[0])

    def test_budget_zero_makes_no_calls(self):
        decisions, used, errors = self.decide(self.good, calls_left=0)
        self.assertEqual((decisions, used), ({}, 0))
        self.assertEqual(len(errors), 1)

    def test_each_headline_is_sent_once_and_new_reports_join_existing_story(self):
        with tempfile.TemporaryDirectory() as tmp:
            state = State(Path(tmp))
            sent = []

            def chat(_settings, _system, user):
                sent.append(user)
                if len(sent) == 1:
                    return self.good
                return {"items": [{"n": 1, "conflict": True, "countries": ["UA"], "urgent": True, "same_as": "S1"}]}

            codes = set(self.gaz.countries)
            first, report = ai_decisions(self.settings, self.items, self.feeds, codes, self.now, state, chat)
            self.assertEqual(report["sent"], 5)
            late = {"id": "i6", "title": "Port attack toll rises", "summary": "", "url": "https://example.org/6",
                    "published": self.now.isoformat(), "source_id": "aljazeera"}
            second, report = ai_decisions(self.settings, self.items + [late], self.feeds, codes, self.now, state, chat)
            self.assertEqual((report["sent"], report["calls_today"]), (1, 2))
            self.assertIn("S1: Missile strike hits port city", sent[1])
            self.assertEqual(second["i6"]["group"], first["i1"]["group"])
            again, report = ai_decisions(self.settings, self.items + [late], self.feeds, codes, self.now, state, chat)
            self.assertEqual((report["sent"], len(sent)), (0, 2))


class MergeCheckTests(unittest.TestCase):
    """Cases taken from the first runs with real headlines (2026-12-29)."""

    def profile(self, *reports):
        made = ai_classify.new_profile()
        for title, countries in reports:
            ai_classify.add_to_profile(made, title, countries)
        return made

    def test_unrelated_headline_cannot_join_a_story(self):
        cuba = self.profile(("World reacts to US strikes on Cuba", ["US", "CU"]), ("Why did the US attack Cuba?", ["US", "CU"]))
        temple = "One dead, five injured in 'targeted' attack at a Sikh temple in California"
        self.assertFalse(ai_classify.plausible_merge(temple, ["US"], cuba))
        self.assertFalse(ai_classify.plausible_merge(temple, [], cuba))

    def test_same_place_or_same_countries_may_join(self):
        cuba = self.profile(("US launches military attack on Cuba, in what Trump calls 'precision strikes'", ["US", "CU"]))
        self.assertTrue(ai_classify.plausible_merge("Trump says US launched strike against Cuba", ["US", "CU"], cuba))
        kyiv = self.profile(("Russian strikes on Ukraine capital kill 4", ["UA", "RU"]))
        self.assertTrue(ai_classify.plausible_merge("Kyiv hit by missiles overnight", ["RU", "UA"], kyiv))  # no shared word
        self.assertTrue(ai_classify.plausible_merge("anything", ["US"], None))  # unknown story: not checked

    def test_rejected_merge_becomes_its_own_story(self):
        now = datetime.now(timezone.utc).isoformat()
        rows = [("bbc-world", "World reacts to US strikes on Cuba"),
                ("guardian-world", "One dead, five injured in 'targeted' attack at a Sikh temple in California")]
        items = [{"id": f"m{n}", "title": title, "summary": "", "url": f"https://example.org/m{n}", "published": now, "source_id": src}
                 for n, (src, title) in enumerate(rows, 1)]
        reply = {"items": [{"n": 1, "conflict": True, "countries": ["US", "CU"], "urgent": True, "same_as": None},
                           {"n": 2, "conflict": True, "countries": ["US"], "urgent": False, "same_as": "N1"}]}
        stats = {}
        settings = Settings(out_dir=Path("."), llm_base_url="http://127.0.0.1:9", llm_api_key="k", llm_model="m")
        decisions, _, _ = ai_classify.classify(settings, items, FEEDS, [], {"US", "CU"}, 5, lambda *_: reply, None, stats)
        self.assertNotEqual(decisions["m1"]["group"], decisions["m2"]["group"])
        self.assertEqual(stats, {"merges_rejected": 1})


class EventStoryTests(unittest.TestCase):
    """One story is one event with all its coverage (decided after the runs of 2026-12-29)."""

    CUBA = [
        "US launches military attack on Cuba, in what Trump calls 'precision strikes'",
        "Trump says US launched strike against Cuba",
        "Why did the US attack Cuba?",
        "Thousands march in Havana to condemn US military strikes",
        "Cuba vows defiance after U.S. military strikes",
        "World reacts to US strikes on Cuba",
        "Cuba's leader says country will not surrender, open to talks",
        "What to Know About the U.S. Military Strikes on Cuba",
    ]

    def test_large_story_needs_a_typical_word_not_just_any_word(self):
        story = ai_classify.new_profile()
        for title in self.CUBA:
            ai_classify.add_to_profile(story, title, ["US", "CU"])
        self.assertTrue(ai_classify.plausible_merge("Thousands rally in Europe against US strikes on Cuba", ["CU", "US", "FR"], story))
        # "talks" is in one of eight reports: not typical of the story, and the countries differ.
        self.assertFalse(ai_classify.plausible_merge("Iran dismisses leaked US talks proposal as spin", ["US", "IR"], story))

    def story(self, rows, urgent=()):
        now = datetime.now(timezone.utc)
        items = [{"id": f"e{n}", "title": title, "summary": "", "url": f"https://example.org/e{n}",
                  "published": now.replace(microsecond=n).isoformat(), "source_id": src} for n, (src, title) in enumerate(rows, 1)]
        decisions = {i["id"]: {"conflict": True, "countries": ["US", "CU"], "urgent": i["title"] in urgent, "group": "g", "title": i["title"]}
                     for i in items}
        return build_stories(items, list(FEEDS.values()), Gazetteer(DATA_DIR / "countries.json"), Settings(out_dir=Path(".")), now, decisions)[0]

    def test_headline_of_a_large_story_is_a_typical_one(self):
        story = self.story([
            ("un-news", "UN chief says attack violates international law"),   # best tier, but one angle of many
            ("france24", "🔴 Live: US strikes on Cuba, Trump speaks"),         # live page: never the headline
            ("un-news", "Security Council LIVE: US strikes on Cuba"),          # live page with the marker in the middle
            ("bbc-world", "US strikes on Cuba: what we know"),
            ("guardian-world", "US launches strikes on Cuba"),
            ("nyt-world", "U.S. Strikes Cuba"),
        ])
        self.assertEqual(story["title"], "US launches strikes on Cuba")  # not the UN statement, not the live page
        self.assertEqual((story["report_count"], len(story["reports"]), len(story["sources"])), (6, 6, 5))
        self.assertFalse(run_module._noisy("Children in Yemen's Sanaa live in fear of going to school"))
        self.assertFalse(run_module._noisy("Israeli air strike interrupts live report in eastern Lebanon"))
        self.assertTrue(run_module._noisy("Iran war live: Araghchi calls US a threat to global peace"))
        self.assertEqual(story["reports"][0]["title"], "U.S. Strikes Cuba")  # newest first
        self.assertEqual(story["credibility"]["score"], 100)  # four or more newsrooms plus an official body

    def test_story_countries_are_the_ones_most_reports_name(self):
        now = datetime.now(timezone.utc)
        items = [{"id": f"c{n}", "title": f"US strikes on Cuba, report {n}", "summary": "", "url": f"https://example.org/c{n}",
                  "published": now.isoformat(), "source_id": "nyt-world"} for n in range(20)]
        decisions = {i["id"]: {"conflict": True, "countries": ["US", "CU"], "urgent": False, "group": "g", "title": i["title"]} for i in items}
        decisions["c7"]["countries"] = ["KR", "CU", "US"]  # one reaction from abroad among twenty reports
        story = build_stories(items, list(FEEDS.values()), Gazetteer(DATA_DIR / "countries.json"), Settings(out_dir=Path(".")), now, decisions)[0]
        self.assertEqual(sorted(story["countries"]), ["CU", "US"])

    def test_report_of_the_incident_names_the_story_before_explainers_and_statements(self):
        rows = [
            ("nyt-world", "Trump's Goals and Justifications for Strike on Cuba Unclear"),
            ("nyt-world", "Why Trump has Struggled to Find a Compliant New Leader in Cuba"),
            ("bbc-world", "Why has the US launched an attack on Cuba?"),
            ("un-news", "US military attack on Cuba violates international law says UN chief"),
            ("breaking-defense", "US launches military attack on Cuba, in what Trump calls 'precision strikes'"),
            ("france24", "US strikes Cuba in a major escalation leading to a diplomatic rupture"),
        ]
        urgent = {rows[3][1], rows[4][1], rows[5][1]}  # what the AI marked as the incident itself
        story = self.story(rows, urgent)
        self.assertEqual(story["title"], "US launches military attack on Cuba, in what Trump calls 'precision strikes'")
        self.assertEqual(story["sources"][0]["id"], "un-news")  # the source list still starts with the best tier


class SecondLookTests(unittest.TestCase):
    """Two large stories about one event are joined after a second question to the model."""

    TITLES = ["US ambassador says Cuba's regime is shaky", "Key moments leading to the U.S. strike on Cuba",
              "Trump says U.S. strike on Cuba targeted weapons", "US launches military attack on Cuba",
              "Witnesses in Havana say they saw drones", "Why has the US launched an attack on Cuba?"]

    def run_twice(self, same):
        now = datetime.now(timezone.utc)
        feeds = ["bbc-world", "nyt-world", "guardian-world", "breaking-defense", "npr-world", "france24"]
        items = [{"id": f"s{n}", "title": title, "summary": "", "url": f"https://example.org/s{n}", "published": now.isoformat(),
                  "source_id": feeds[n]} for n, title in enumerate(self.TITLES)]
        label = {"items": [{"n": n + 1, "conflict": True, "countries": ["US", "CU"], "urgent": n == 3,
                            "same_as": None if n in (0, 3) else ("N1" if n < 3 else "N4")} for n in range(6)]}
        asked = []

        def chat(_settings, _system, user):
            if user.startswith("PAIR"):
                asked.append(user)
                return {"pairs": [{"n": 1, "same": same}]}
            return label

        settings = Settings(out_dir=Path("."), llm_base_url="http://127.0.0.1:9", llm_api_key="k", llm_model="m")
        with tempfile.TemporaryDirectory() as tmp:
            state = State(Path(tmp))
            decisions, report = ai_decisions(settings, items, list(FEEDS.values()), {"US", "CU"}, now, state, chat)
            _, again = ai_decisions(settings, items, list(FEEDS.values()), {"US", "CU"}, now, state, chat)
        stories = build_stories(items, list(FEEDS.values()), Gazetteer(DATA_DIR / "countries.json"), settings, now, decisions)
        return stories, report, again, asked

    def test_same_event_becomes_one_story_and_is_asked_once(self):
        stories, report, again, asked = self.run_twice(same=True)
        self.assertEqual((len(stories), stories[0]["report_count"]), (1, 6))
        self.assertEqual(stories[0]["title"], "US launches military attack on Cuba")  # the report marked as the incident
        self.assertEqual((report["stories_compared"], report["stories_joined"], report["calls"]), (1, 1, 2))
        self.assertEqual((len(asked), again["stories_compared"], again["calls"]), (1, 0, 0))
        self.assertIn("A (3 reports)", asked[0])

    def test_different_events_stay_apart_and_the_answer_is_remembered(self):
        stories, report, again, asked = self.run_twice(same=False)
        self.assertEqual(sorted(s["report_count"] for s in stories), [3, 3])
        self.assertEqual((report["stories_joined"], len(asked), again["stories_compared"]), (0, 1, 0))

    def test_small_or_unrelated_stories_are_not_compared(self):
        def reports(n, countries):
            return [{"title": "t", "countries": countries}] * n

        groups = {"a": reports(5, ["US", "CU"]), "b": reports(3, ["CU", "US"]), "c": reports(2, ["US", "CU"]), "d": reports(4, ["UA", "RU"])}
        self.assertEqual(ai_classify.merge_candidates(groups, {}), [("a", "b")])
        self.assertEqual(ai_classify.merge_candidates(groups, {ai_classify.pair_key("b", "a"): False}), [])


class AutoConflictTests(unittest.TestCase):
    """Countries in the news that no hand-written entry covers are listed from report volume."""

    def setUp(self):
        self.names = Gazetteer(DATA_DIR / "countries.json").countries
        self.registry = [{"id": "sudan", "names": {"en": "Sudan"}, "countries": ["SD"], "keywords": ["sudan"], "status": "unverified"}]
        self.now = datetime.now(timezone.utc)

    def story(self, sid, title, countries, reports, outlets):
        return {"id": sid, "title": title, "countries": countries, "published": self.now.isoformat(), "priority": "low",
                "credibility": {"score": 50}, "report_count": reports, "sources": [{"id": o} for o in outlets]}

    def test_enough_reports_from_enough_outlets_add_an_entry_first(self):
        stories = [
            self.story("a", "US launches military attack on Cuba", ["US", "CU"], 80, ["bbc", "nyt", "guardian", "npr"]),
            self.story("b", "Albanese says Australia doesn't support strikes on Cuba", ["CU", "US", "AU"], 1, ["guardian"]),
            self.story("c", "Sudan says paramilitaries attacked from Ethiopia", ["SD", "ET"], 9, ["bbc", "nyt", "france24"]),  # hand-written entry
            self.story("d", "Hasina denied entry into Bangladesh", ["BD", "IN"], 6, ["bbc", "npr", "france24", "nyt", "guardian"]),  # too few reports
            self.story("e", "Putin admits missile entered Finnish airspace", ["RU", "FI"], 12, ["bbc", "npr", "france24"]),       # too few outlets
        ]
        listed = build_conflicts(self.registry, stories, self.names, Settings(out_dir=Path(".")), {}, self.now)
        self.assertEqual([c["id"] for c in listed], ["auto-CU-US", "sudan"])
        auto = listed[0]
        self.assertEqual((auto["status"], auto["story_count"], auto["report_count"], auto["outlet_count"]), ("auto", 2, 81, 4))
        self.assertEqual((auto["names"]["ko"], auto["names"]["en"]), ("쿠바 – 미국", "Cuba – United States"))
        self.assertEqual(len(auto["names"]), 10)
        self.assertEqual((listed[1]["story_count"], listed[1]["report_count"]), (1, 9))

    def test_listed_entry_stays_for_a_week_after_the_reports_stop(self):
        from datetime import timedelta

        memory = {}
        settings = Settings(out_dir=Path("."))
        big = [self.story("a", "US launches military attack on Cuba", ["US", "CU"], 80, ["bbc", "nyt", "guardian", "npr"])]
        build_conflicts(self.registry, big, self.names, settings, memory, self.now)
        small = [self.story("a", "US launches military attack on Cuba", ["US", "CU"], 2, ["bbc"])]
        soon = build_conflicts(self.registry, small, self.names, settings, memory, self.now + timedelta(days=3))
        self.assertEqual((soon[0]["id"], soon[0]["story_count"]), ("auto-CU-US", 1))   # below the bar, still listed
        quiet = build_conflicts(self.registry, [], self.names, settings, memory, self.now + timedelta(days=6))
        self.assertEqual((quiet[0]["id"], quiet[0]["story_count"]), ("auto-CU-US", 0))  # no reports left, still listed
        gone = build_conflicts(self.registry, [], self.names, settings, memory, self.now + timedelta(days=8))
        self.assertEqual([c["id"] for c in gone], ["sudan"])
        self.assertEqual(memory, {})

    def test_without_country_names_nothing_is_added(self):
        stories = [self.story("a", "US launches military attack on Cuba", ["US", "CU"], 80, ["bbc", "nyt", "guardian"])]
        self.assertEqual([c["id"] for c in build_conflicts(self.registry, stories)], ["sudan"])


class RobustnessTests(unittest.TestCase):
    def test_gzip_feed_is_unpacked(self):
        import gzip
        import io

        from renbode_pipeline.fetch import read_body

        class Reply:
            def __init__(self, body, headers):
                self.body, self.headers = io.BytesIO(body), headers

            def read(self, limit):
                return self.body.read(limit)

        raw = (FIXTURES / "bbc-world.xml").read_bytes()
        packed = gzip.compress(raw)
        self.assertEqual(read_body(Reply(packed, {})), raw)  # packed although the header does not say so
        self.assertEqual(read_body(Reply(packed, {"Content-Encoding": "gzip"})), raw)
        self.assertEqual(read_body(Reply(raw, {})), raw)
        with self.assertRaisesRegex(ValueError, "not a feed"):
            parse_feed(packed, FEEDS["bbc-world"])

    def test_busy_writing_model_hands_over_to_translation_model(self):
        from renbode_pipeline.llm import LLMError

        settings = Settings(out_dir=Path("."), llm_base_url="http://127.0.0.1:9", llm_api_key="k", llm_model="",
                            llm_model_classify="light", llm_model_briefing="strong", llm_model_translate="bulk")
        doc = {"headline": "H", "sections": [{"title": "T", "text": "X", "story_ids": ["s1"]}]}
        used = []

        def fake(cfg, system, user, model=None, **_):
            used.append(model)
            if model == "strong":
                raise LLMError("HTTP 503")
            return doc

        story = {"id": "s1", "title": "T", "priority": "high", "credibility": {"score": 80}, "sources": [{"name": "A"}]}
        original = briefing.chat_json
        briefing.chat_json = fake
        try:
            brief = briefing.build(settings, [story])
        finally:
            briefing.chat_json = original
        self.assertEqual(used, ["strong"] + ["bulk"] * 10)
        self.assertEqual((brief["ai_generated"], brief["model"], len(brief["texts"])), (True, "bulk", 10))
        self.assertEqual(brief["errors"], ["write #1: HTTP 503"])

    def test_failed_translation_gets_a_second_try(self):
        from renbode_pipeline.llm import LLMError

        settings = Settings(out_dir=Path("."), llm_base_url="http://127.0.0.1:9", llm_api_key="k", llm_model="m")
        doc = {"headline": "H", "sections": [{"title": "T", "text": "X", "story_ids": ["s1"]}]}
        seen = []

        def fake(cfg, system, user, model=None, **_):
            seen.append(system)
            if "pt-BR" in system and sum("pt-BR" in s for s in seen) == 1:
                raise LLMError("TimeoutError: The read operation timed out")
            return doc

        story = {"id": "s1", "title": "T", "priority": "high", "credibility": {"score": 80}, "sources": [{"name": "A"}]}
        original = briefing.chat_json
        briefing.chat_json = fake
        try:
            brief = briefing.build(settings, [story])
        finally:
            briefing.chat_json = original
        self.assertEqual(len(brief["texts"]), 10)
        self.assertEqual(len(seen), 11)  # 1 write + 9 translations + 1 repeat
        self.assertEqual(len(brief["errors"]), 1)

    def test_story_title_comes_from_the_independent_newsroom_of_the_best_tier(self):
        now = datetime.now(timezone.utc)
        rows = [("aljazeera", "Loaded wording from a publicly funded outlet", 0), ("guardian-world", "Plain wording", 5)]
        items = [{"id": f"t{n}", "title": title, "summary": "", "url": f"https://example.org/t{n}",
                  "published": now.replace(microsecond=late).isoformat(), "source_id": src} for n, (src, title, late) in enumerate(rows, 1)]
        decisions = {i["id"]: {"conflict": True, "countries": ["PS"], "urgent": False, "group": "g", "title": i["title"]} for i in items}
        settings = Settings(out_dir=Path("."))
        story = build_stories(items, list(FEEDS.values()), Gazetteer(DATA_DIR / "countries.json"), settings, now, decisions)[0]
        self.assertEqual(story["title"], "Plain wording")  # although the other report came first
        self.assertEqual(len(story["sources"]), 2)


class ModelChoiceTests(unittest.TestCase):
    def test_each_task_gets_its_own_model_with_fallbacks(self):
        base = dict(out_dir=Path("."), llm_base_url="http://127.0.0.1:9", llm_api_key="k")
        both = Settings(**base, llm_model="general", llm_model_classify="light", llm_model_briefing="strong")
        self.assertEqual((both.model_for("classify"), both.model_for("briefing")), ("light", "strong"))
        general = Settings(**base, llm_model="general", llm_model_classify="", llm_model_briefing="")
        self.assertEqual((general.model_for("classify"), general.model_for("briefing")), ("general", "general"))
        one = Settings(**base, llm_model="", llm_model_classify="light", llm_model_briefing="")
        self.assertTrue(one.llm_enabled)
        self.assertEqual(one.model_for("briefing"), "light")
        none = Settings(**base, llm_model="", llm_model_classify="", llm_model_briefing="")
        self.assertFalse(none.llm_enabled)

    def test_translation_can_use_its_own_model(self):
        base = dict(out_dir=Path("."), llm_base_url="http://127.0.0.1:9", llm_api_key="k", llm_model="")
        three = Settings(**base, llm_model_classify="light", llm_model_briefing="strong", llm_model_translate="bulk")
        self.assertEqual([three.model_for(t) for t in ("classify", "briefing", "translate")], ["light", "strong", "bulk"])
        two = Settings(**base, llm_model_classify="light", llm_model_briefing="strong", llm_model_translate="")
        self.assertEqual(two.model_for("translate"), "strong")  # unchanged behaviour without the new setting

    def test_briefing_and_labelling_send_their_own_model_name(self):
        settings = Settings(out_dir=Path("."), llm_base_url="http://127.0.0.1:9", llm_api_key="k",
                            llm_model="", llm_model_classify="light", llm_model_briefing="strong")
        used = []
        doc = {"headline": "H", "sections": [{"title": "T", "text": "X", "story_ids": ["s1"]}]}

        def fake(cfg, system, user, model=None, **_):
            used.append(model)
            return {"items": [{"n": 1, "conflict": False}]} if "label news headlines" in system else doc

        story = {"id": "s1", "title": "T", "priority": "high", "credibility": {"score": 80}, "sources": [{"name": "A"}]}
        original = (briefing.chat_json, run_module.chat_json)
        briefing.chat_json = run_module.chat_json = fake
        try:
            brief = briefing.build(settings, [story])
            now = datetime.now(timezone.utc)
            item = {"id": "i1", "title": "t", "summary": "", "url": "https://example.org/1", "published": now.isoformat(), "source_id": "bbc-world"}
            ai_decisions(settings, [item], list(FEEDS.values()), {"UA"}, now, State(None))
        finally:
            briefing.chat_json, run_module.chat_json = original
        self.assertEqual(used, ["strong"] * 10 + ["light"])  # 1 write + 9 translations, then 1 labelling call
        self.assertEqual((brief["model"], len(brief["texts"])), ("strong", 10))


class OutageTests(unittest.TestCase):
    """The network or a source being down is recorded, and is not a failure of the program."""

    def test_aircraft_outage_is_recorded_and_keeps_last_snapshot(self):
        import urllib.error

        with tempfile.TemporaryDirectory() as tmp:
            out, state_dir = Path(tmp) / "data", Path(tmp) / "state"
            settings = Settings(out_dir=out, state_dir=state_dir, llm_base_url="", llm_api_key="", llm_model="")
            state = State(state_dir)
            now = datetime(2026, 12, 30, 6, 0, tzinfo=timezone.utc)
            good = {"generated_at": now.isoformat(), "attribution": "x", "note": "", "received": 1, "aircraft": aircraft.parse(
                {"ac": [{"hex": "ae01", "flight": "RCH1 ", "t": "C17", "lat": 10.0, "lon": 20.0, "alt_baro": 30000, "gs": 400, "track": 90, "seen_pos": 2}]})}
            first = run_module.stage_aircraft(settings, None, now, state, getter=lambda timeout: good)
            self.assertEqual(first["aircraft"], 1)
            before = (out / "aircraft.json").read_text()

            def offline(timeout):
                raise urllib.error.URLError("no route to host")

            def garbage(timeout):
                raise ValueError("Expecting value: line 1 column 1 (char 0)")

            for broken in (offline, garbage):
                result = run_module.stage_aircraft(settings, None, now, state, getter=broken)
                self.assertIn("outage", result)
                self.assertIsNone(result["aircraft"])
            self.assertEqual((out / "aircraft.json").read_text(), before)
            self.assertEqual(state.load("aircraft_outage.json", {})["runs"], 2)
            run_module.stage_aircraft(settings, None, now, state, getter=lambda timeout: good)
            self.assertEqual(state.load("aircraft_outage.json", {}), {})

    def test_a_source_that_says_too_many_requests_is_left_alone_for_a_while(self):
        import urllib.error
        from datetime import timedelta

        from renbode_pipeline.run import stage_aircraft

        with tempfile.TemporaryDirectory() as tmp:
            state = State(Path(tmp) / "state")
            settings = Settings(out_dir=Path(tmp) / "data")
            start = datetime(2026, 12, 31, 3, 0, tzinfo=timezone.utc)
            asked = []

            def refuse(timeout):
                asked.append(1)
                raise urllib.error.HTTPError("https://example.org", 429, "Too Many Requests", {}, None)

            def answer(timeout):
                asked.append(1)
                return {"generated_at": start.isoformat(), "aircraft": []}

            for minute, expected in ((0, 1), (1, 1), (2, 2), (3, 2), (5, 2), (6, 3), (13, 3), (14, 4)):   # waits 2, then 4, then 8 minutes
                report = stage_aircraft(settings, None, start + timedelta(minutes=minute), state, getter=refuse)
                self.assertEqual(len(asked), expected, minute)
                self.assertIsNone(report["aircraft"])
            self.assertTrue(stage_aircraft(settings, None, start + timedelta(minutes=15), state, getter=refuse)["waiting"])
            report = stage_aircraft(settings, None, start + timedelta(minutes=31), state, getter=answer)   # the wait is over and it answers
            self.assertEqual(report["aircraft"], 0)
            stage_aircraft(settings, None, start + timedelta(minutes=32), state, getter=refuse)             # a new refusal starts at 2 minutes again
            self.assertEqual(state.load("aircraft_outage.json", {})["refused"], 1)

    def test_outage_exits_zero_but_a_program_fault_exits_one(self):
        import urllib.error

        original = aircraft.snapshot
        try:
            with tempfile.TemporaryDirectory() as tmp:
                def offline(timeout=20):
                    raise urllib.error.URLError("temporary failure in name resolution")

                aircraft.snapshot = offline
                self.assertEqual(main(["aircraft", "--out", str(Path(tmp) / "data"), "--state", str(Path(tmp) / "state")]), 0)
                report = json.loads((Path(tmp) / "state" / "last_report.aircraft.json").read_text())["report"]
                self.assertIn("outage", report)

                def fault(timeout=20):
                    raise KeyError("a bug, not the network")

                aircraft.snapshot = fault
                self.assertEqual(main(["aircraft", "--out", str(Path(tmp) / "data"), "--state", str(Path(tmp) / "state")]), 1)
        finally:
            aircraft.snapshot = original

    def test_news_run_says_when_no_source_answered(self):
        original = run_module.fetch_all
        try:
            with tempfile.TemporaryDirectory() as tmp:
                out, state_dir = Path(tmp) / "data", Path(tmp) / "state"
                settings = Settings(out_dir=out, state_dir=state_dir, llm_base_url="", llm_api_key="", llm_model="")

                def all_down(feeds, timeout, cache, unchanged=None):
                    return [], [{"source_id": f["id"], "error": "URLError: offline"} for f in feeds]

                run_module.fetch_all = all_down
                result = stage_news(settings, None, datetime.now(timezone.utc), State(state_dir))
                self.assertTrue(result["outage"])
                self.assertEqual(json.loads((out / "stories.json").read_text())["sources_reached"], 0)
        finally:
            run_module.fetch_all = original


class TrackTests(unittest.TestCase):
    def test_trail_grows_only_when_the_aircraft_moves_and_old_aircraft_are_forgotten(self):
        memory = {}
        start = datetime(2026, 12, 30, 6, 0, tzinfo=timezone.utc)

        def plane(lon):
            return {"hex": "ae01", "lat": 10.0, "lon": lon, "position_age_s": 0}

        from datetime import timedelta
        first = [plane(20.0)]
        aircraft.add_tracks(first, memory, start)
        self.assertEqual(first[0]["track"], [[20.0, 10.0]])
        same = [plane(20.001)]
        aircraft.add_tracks(same, memory, start + timedelta(minutes=1))
        self.assertEqual(len(same[0]["track"]), 1)  # too small a move adds no point
        for minute in range(2, 30):
            current = [plane(20.0 + minute * 0.1)]
            aircraft.add_tracks(current, memory, start + timedelta(minutes=minute))
        self.assertLessEqual(len(current[0]["track"]), aircraft.TRACK_POINTS)
        self.assertEqual(current[0]["track"][-1], [22.9, 10.0])
        self.assertTrue(current[0]["position_time"].startswith("2026-12-30T06:29"))
        aircraft.add_tracks([], memory, start + timedelta(minutes=80))
        self.assertEqual(memory, {})


class TitleTests(unittest.TestCase):
    """Headlines in the other languages: translated once, remembered, capped per day."""

    def setUp(self):
        from renbode_pipeline import titles

        self.titles = titles
        self.settings = Settings(out_dir=Path("."), llm_base_url="http://127.0.0.1:9", llm_api_key="k", llm_model="m")
        self.now = datetime(2026, 12, 30, 6, 0, tzinfo=timezone.utc)

    def stories(self, count):
        return [{"id": f"s{n}", "title": f"Headline number {n}", "priority": "high" if n == 3 else "low",
                 "updated": f"2026-12-30T05:{n:02d}:00+00:00"} for n in range(count)]

    def fake(self, calls, drop=None):
        def chat(cfg, system, user, **kw):
            calls.append((user, kw.get("model")))
            lines = [line for line in user.splitlines() if line[:1].isdigit()]
            items = []
            for line in lines:
                n, text = line.split(". ", 1)
                if drop and drop in text:
                    items.append({"n": int(n), "ko": text})  # incomplete answer: other languages missing
                else:
                    items.append({"n": int(n), **{code: f"{code}:{text}" for code in self.titles.TARGETS}})
            return {"items": items}
        return chat

    def test_one_unreadable_answer_does_not_stop_the_rest(self):
        from renbode_pipeline.llm import LLMError

        calls, good = [], self.fake([])

        def chat(cfg, system, user, **kw):
            calls.append(user)
            if len(calls) == 1:
                raise LLMError("model did not return JSON: Expecting ',' delimiter")
            return good(cfg, system, user, **kw)

        stories = self.stories(self.titles.BATCH * 2)
        report = self.titles.translate(self.settings, stories, {}, {}, self.now, chat=chat)
        self.assertEqual(len(calls), 2)
        self.assertEqual(report["translated"], self.titles.BATCH)
        self.assertEqual(report["waiting"], self.titles.BATCH)

        def always_garbled(cfg, system, user, **kw):
            calls.append(user)
            raise LLMError("model did not return JSON: nothing")

        calls.clear()
        self.titles.translate(self.settings, self.stories(self.titles.BATCH * 6), {}, {}, self.now, chat=always_garbled)
        self.assertEqual(len(calls), 3)  # gives up for this run after three

    def test_translates_once_and_remembers(self):
        calls, memory, budget = [], {}, {}
        stories = self.stories(10)
        report = self.titles.translate(self.settings, stories, memory, budget, self.now, chat=self.fake(calls))
        self.assertEqual(report["translated"], 10)
        self.assertEqual(len(calls), 2)  # 8 + 2
        self.assertIn("Headline number 3", calls[0][0].splitlines()[2])  # the urgent story goes first
        self.assertEqual(calls[0][1], "m")
        self.assertEqual(stories[0]["titles"]["ko"], "ko:Headline number 0")
        self.assertEqual(sorted(stories[0]["titles"]), sorted(self.titles.TARGETS))
        again = self.stories(10)
        report = self.titles.translate(self.settings, again, memory, budget, self.now, chat=self.fake(calls))
        self.assertEqual((len(calls), report["calls"], report["waiting"]), (2, 0, 0))
        self.assertEqual(again[5]["titles"]["ar"], "ar:Headline number 5")

    def test_incomplete_answer_is_not_used_and_daily_cap_holds(self):
        calls, memory, budget = [], {}, {}
        stories = self.stories(3)
        report = self.titles.translate(self.settings, stories, memory, budget, self.now, chat=self.fake(calls, drop="number 1"))
        self.assertEqual((report["translated"], report["waiting"]), (2, 1))
        self.assertNotIn("titles", stories[1])
        capped = Settings(out_dir=Path("."), llm_base_url="http://127.0.0.1:9", llm_api_key="k", llm_model="m", max_title_calls_per_day=1)
        report = self.titles.translate(capped, self.stories(3), memory, budget, self.now, chat=self.fake(calls, drop="number 1"))
        self.assertEqual(len(calls), 1)  # the cap was already reached by the first call today
        self.assertTrue(report["errors"])

    def test_busy_model_leaves_headlines_waiting_and_no_key_means_no_calls(self):
        from renbode_pipeline.llm import LLMError

        def busy(cfg, system, user, **kw):
            raise LLMError("HTTP 503")

        stories = self.stories(2)
        report = self.titles.translate(self.settings, stories, {}, {}, self.now, chat=busy)
        self.assertEqual((report["translated"], report["waiting"], report["calls"]), (0, 2, 1))
        calls = []
        off = Settings(out_dir=Path("."), llm_base_url="", llm_api_key="", llm_model="")
        self.titles.translate(off, self.stories(2), {}, {}, self.now, chat=self.fake(calls))
        self.assertEqual(calls, [])

    def test_old_translations_are_forgotten(self):
        from datetime import timedelta

        memory, budget = {}, {}
        self.titles.translate(self.settings, self.stories(2), memory, budget, self.now, chat=self.fake([]))
        self.assertEqual(len(memory), 2)
        later = self.now + timedelta(hours=self.titles.KEEP_HOURS + 1)
        self.titles.translate(self.settings, [], memory, budget, later, chat=self.fake([]))
        self.assertEqual(memory, {})

    def test_alerts_carry_the_translated_headline(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, state_dir = Path(tmp) / "data", Path(tmp) / "state"
            settings = Settings(out_dir=out, state_dir=state_dir, llm_base_url="http://127.0.0.1:9", llm_api_key="k", llm_model="m")

            def no_labels(cfg, system, user, **kw):  # labelling answers nothing: the keyword rules take over
                return {"items": []}

            now = datetime.now(timezone.utc)
            stage_news(settings, FIXTURES, now, State(state_dir), chat=no_labels, title_chat=self.fake([]))
            alerts = json.loads((out / "alerts.json").read_text())["alerts"]
            stories = json.loads((out / "stories.json").read_text())
            if alerts:
                self.assertTrue(alerts[0]["titles"]["ko"].startswith("ko:"))
                self.assertIn("countries", alerts[0])
                self.assertGreaterEqual(alerts[0]["outlets"], 1)
            self.assertTrue(all("titles" in s for s in stories["stories"]))
            self.assertEqual(stories["sources_reached"], stories["sources_total"])


class EndToEndTests(unittest.TestCase):
    def test_all_stages_write_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = main(["all", "--out", tmp, "--fixtures", str(FIXTURES), "--sample"])
            self.assertEqual(code, 0)
            out = Path(tmp)
            stories = json.loads((out / "stories.json").read_text())
            self.assertEqual(len(stories["stories"]), 4)
            self.assertIn("IS", stories["countries"])
            self.assertEqual(len(json.loads((out / "alerts.json").read_text())["alerts"]), 2)
            self.assertEqual(len(json.loads((out / "aircraft.json").read_text())["aircraft"]), 3)
            brief = json.loads((out / "briefing.json").read_text())
            self.assertEqual(sorted(brief["texts"]), sorted(LANGUAGES))
            meta = json.loads((out / "meta.json").read_text())
            self.assertTrue(meta["sample"])
            self.assertEqual(sorted(meta), ["app", "attribution", "languages", "sample"])  # nothing internal is public
            self.assertEqual(len(json.loads((out / "conflicts.json").read_text())["conflicts"]), 7)


class AuditTests(unittest.TestCase):
    """Faults found by reading the code again (2026-12-31)."""

    def answers(self, *bodies):
        import io
        from unittest import mock

        replies = [io.BytesIO(json.dumps(body).encode()) for body in bodies]
        return mock.patch("urllib.request.urlopen", side_effect=lambda *a, **k: replies.pop(0))

    def test_an_answer_without_text_is_an_error_not_a_crash(self):
        from unittest import mock

        from renbode_pipeline import llm

        settings = Settings(out_dir=Path("."), llm_base_url="http://x/v1", llm_api_key="k", llm_model="m")
        empty = {"choices": [{"finish_reason": "content_filter", "message": {"content": None}}]}
        with self.answers(empty, {"choices": [{"message": None}]}), mock.patch("time.sleep") as sleep:
            with self.assertRaisesRegex(llm.LLMError, "empty answer.*content_filter|empty answer"):
                llm.chat_json(settings, "s", "u", retries=2)
            self.assertEqual(sleep.call_count, 1)  # between the tries, not after the last one
        with self.answers(empty, {"choices": [{"message": {"content": '{"ok": true}'}}]}), mock.patch("time.sleep"):
            self.assertEqual(llm.chat_json(settings, "s", "u", retries=2), {"ok": True})
        with self.answers({"error": "odd"}, []), mock.patch("time.sleep"):
            with self.assertRaises(llm.LLMError):
                llm.chat_json(settings, "s", "u", retries=2)

    def test_document_type_far_into_the_feed_is_still_refused(self):
        padded = b"<?xml version='1.0'?><!--" + b"x" * 6000 + b"--><!DOCTYPE rss [<!ENTITY a 'b'>]><rss><channel/></rss>"
        with self.assertRaisesRegex(ValueError, "DOCTYPE"):
            parse_feed(padded, FEEDS["bbc-world"])
        harmless = (FIXTURES / "bbc-world.xml").read_bytes().replace(b"</channel>", b"<item><title>What is a &lt;!DOCTYPE declaration</title></item></channel>")
        self.assertTrue(parse_feed(harmless, FEEDS["bbc-world"]))  # the words inside a headline are no declaration

    def test_publishers_descriptions_stay_out_of_the_public_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out, state = Path(tmp) / "data", State(Path(tmp) / "state")
            now = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)
            stage_news(Settings(out_dir=out), FIXTURES, now, state)
            public = json.loads((out / "stories.json").read_text())["stories"]
            self.assertTrue(public)
            self.assertFalse([story for story in public if "summary" in story])
            kept = state.load("summaries.json", {})
            self.assertEqual(sorted(kept), sorted(story["id"] for story in public))
            self.assertTrue(any(kept.values()))
            # The briefing writer still gets them.
            seen = []
            original = briefing.build
            try:
                briefing.build = lambda settings, stories, when=None: seen.extend(stories) or original(settings, stories, when)
                run_module.briefing_mod.build = briefing.build
                stage_briefing(Settings(out_dir=out), None, now, state)
            finally:
                briefing.build = run_module.briefing_mod.build = original
            self.assertEqual({story["id"]: story["summary"] for story in seen}, kept)
            self.assertNotIn("summary", (out / "briefing.json").read_text())

    def test_only_one_stage_at_a_time_changes_the_alert_list(self):
        import threading
        import time as clock

        with tempfile.TemporaryDirectory() as tmp:
            first, second = State(Path(tmp)), State(Path(tmp))  # two stages, two processes in real life
            order = []

            def other():
                with second.publishing():
                    order.append("second in")

            with first.publishing():
                with first.publishing():  # the stage that holds it may enter again
                    order.append("first in")
                thread = threading.Thread(target=other)
                thread.start()
                clock.sleep(0.3)
                order.append("first out")
            thread.join(5)
            self.assertEqual(order, ["first in", "first out", "second in"])
            with State(None).publishing():  # without a working folder there is nothing to share
                pass
            lock = Path(tmp) / "publish.lock"
            lock.chmod(0o444)                # made by another account: reading is enough to lock
            with State(Path(tmp)).publishing():
                order.append("read-only lock file")
            blocked = Path(tmp) / "file-not-folder"
            blocked.write_text("")
            with State(blocked / "state").publishing():  # no lock to be had: the stage still runs
                order.append("no lock")
            self.assertEqual(order[-2:], ["read-only lock file", "no lock"])


if __name__ == "__main__":
    unittest.main()
