# SPDX-License-Identifier: AGPL-3.0-only
"""Posts of Bluesky accounts as a faster, unverified layer. Offline: answers are made here."""
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

os.environ["RENBODE_SOCIAL_FILE"] = os.devnull

from renbode_pipeline import credibility, social, speech
from renbode_pipeline.config import DATA_DIR, Settings
from renbode_pipeline.fetch import load_feeds
from renbode_pipeline.run import State, stage_briefing, stage_news

NOW = datetime(2026, 12, 31, 3, 0, tzinfo=timezone.utc)
FEEDS = load_feeds(DATA_DIR / "feeds.json")
FIXTURES_DIR = Path(__file__).parent / "fixtures"


def post(handle, key, text, minutes_ago=5, **more):
    stamp = (NOW - timedelta(minutes=minutes_ago)).strftime("%Y-%m-%dT%H:%M:%S.000Z")
    row = {"post": {"uri": f"at://did:plc:{handle.split('.')[0]}/app.bsky.feed.post/{key}", "author": {"handle": handle},
                    "record": {"text": text, "createdAt": stamp, "langs": ["en"]}, "indexedAt": stamp}}
    row.update(more.pop("row", {}))
    row["post"]["record"].update(more)
    return row


def accounts_file(folder, entries=None):
    path = Path(folder) / "social.json"
    path.write_text(json.dumps({"accounts": entries if entries is not None else [
        {"handle": "wire.example", "name": "Wire", "kind": "publisher", "tier": 1, "type": "wire", "owner": "Wire Co"},
        {"handle": "anna.example", "name": "Anna", "kind": "observer", "tier": 1},
        {"handle": "ben.example", "name": "Ben", "kind": "observer", "tier": 3},
        {"handle": "cho.example", "name": "Cho", "kind": "observer", "tier": 3},
    ]}))
    return path


class ListTests(unittest.TestCase):
    def test_the_shipped_list_is_well_formed(self):
        accounts = social.load_accounts(DATA_DIR / "social.json")
        self.assertGreaterEqual(len(accounts), 15)
        self.assertEqual(len({a["id"] for a in accounts}), len(accounts))
        feed_owners = {f["owner"] for f in FEEDS}
        by_id = {a["id"]: a for a in accounts}
        # A newsroom's account and its feed are one voice: the owner is written the same way.
        for handle, owner in (("theguardian.com", "Guardian Media Group"), ("nytimes.com", "The New York Times Company"),
                              ("aljazeera.com", "Al Jazeera Media Network"), ("france24.com", "France Médias Monde"), ("unhcr.org", "United Nations")):
            self.assertEqual(by_id[f"bsky:{handle}"]["owner"], owner)
            self.assertIn(owner, feed_owners)
        self.assertTrue(all(a["type"] == "observer" for a in accounts if a["id"] in ("bsky:trbrtc.bsky.social", "bsky:geoconfirmed.org")))
        self.assertTrue(all(a["name"].endswith("(Bluesky)") for a in accounts))

    def test_entries_that_are_not_understood_are_left_out(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = accounts_file(tmp, [
                {"handle": "good.example", "kind": "observer", "type": "wire", "tier": 1},   # an observer cannot be made a wire service
                {"handle": "Good.Example", "kind": "observer"},                                # twice
                {"handle": "no kind.example", "kind": "observer"}, {"handle": "x.example"}, {"handle": "bad/../x", "kind": "publisher"},
                {"handle": "off.example", "kind": "publisher", "off": True}, "text", {"handle": "pub.example", "kind": "publisher", "type": "nonsense"},
            ])
            found = social.load_accounts(path)
            self.assertEqual([(a["handle"], a["type"]) for a in found], [("good.example", "observer"), ("pub.example", "independent")])
            self.assertEqual(social.load_accounts(Path(tmp) / "missing.json"), [])


class ParseTests(unittest.TestCase):
    def setUp(self):
        self.account = {"id": "bsky:anna.example", "handle": "anna.example", "langs": ["en"]}

    def test_own_posts_become_items_and_the_rest_is_left_out(self):
        answer = {"feed": [
            post("anna.example", "aaa1", "Explosions heard in the port city, residents report a drone attack near the fuel depot"),
            post("anna.example", "aaa2", "Somebody else's words", row={"reason": {"$type": "app.bsky.feed.defs#reasonRepost"}}),
            post("anna.example", "aaa3", "A reply inside a conversation about the attack on the depot", reply={"parent": {}}),
            post("other.example", "aaa4", "A post written by another account that slipped into the answer"),
            post("anna.example", "aaa5", "Вибухи в портовому місті, повідомляють про атаку дронів", langs=["uk"]),
            post("anna.example", "aaa6", "too short"),
            {"post": "nonsense"}, "nonsense",
        ]}
        items = social.parse_posts(answer, self.account)
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["url"], "https://bsky.app/profile/anna.example/post/aaa1")
        self.assertEqual((item["source_id"], item["summary"]), ("bsky:anna.example", ""))
        self.assertEqual(item["published"], (NOW - timedelta(minutes=5)).isoformat())
        self.assertEqual(social.parse_posts({"feed": "nonsense"}, self.account), [])

    def test_a_clock_set_back_or_forward_does_not_move_the_post(self):
        seen = NOW - timedelta(minutes=5)
        for written, expected in ((seen - timedelta(days=3), seen), (seen + timedelta(hours=2), seen), (seen - timedelta(minutes=2), seen - timedelta(minutes=2))):
            row = post("anna.example", "bbb1", "Shelling reported along the northern front line this morning")
            row["post"]["record"]["createdAt"] = written.isoformat()
            self.assertEqual(social.parse_posts({"feed": [row]}, self.account)[0]["published"], expected.isoformat())

    def test_long_text_is_cut_and_a_bare_link_card_gives_its_title(self):
        long = post("anna.example", "ccc1", "word " * 100)
        card = post("anna.example", "ccc2", "")
        card["post"]["embed"] = {"external": {"title": "Missile strike hits power plant in the east, officials say"}}
        items = social.parse_posts({"feed": [long, card]}, self.account)
        self.assertLessEqual(len(items[0]["title"]), social.MAX_TEXT + 1)
        self.assertTrue(items[0]["title"].endswith("…"))
        self.assertEqual(items[1]["title"], "Missile strike hits power plant in the east, officials say")


class FetchTests(unittest.TestCase):
    def test_a_failed_account_keeps_its_posts_and_the_time_budget_rotates(self):
        with tempfile.TemporaryDirectory() as tmp:
            accounts = social.load_accounts(accounts_file(tmp))
            asked = []

            def getter(method, params, timeout):
                asked.append(params["actor"])
                if params["actor"] == "ben.example" and len(asked) > 4:
                    raise TimeoutError("slow")
                return {"feed": [post(params["actor"], "k1", f"Drone attack reported near the border by {params['actor']} today")]}

            memory = {}
            items, failures = social.fetch_posts(accounts, memory, getter=getter)
            self.assertEqual((len(items), failures, memory["next"]), (4, [], 0))
            items, failures = social.fetch_posts(accounts, memory, getter=getter)
            self.assertEqual(len(items), 4)                       # Ben's remembered post is still there
            self.assertEqual([f["id"] for f in failures], ["bsky:ben.example"])
            ticks = iter([0, 0, 50, 50, 50])
            asked.clear()
            social.fetch_posts(accounts, memory, budget=40, getter=getter, clock=lambda: next(ticks, 50))
            self.assertEqual(asked, ["wire.example"])             # out of time after one
            asked.clear()
            social.fetch_posts(accounts, memory, getter=getter)
            self.assertEqual(asked[0], "anna.example")            # the next run starts where this one stopped
            self.assertEqual(social.fetch_posts([], {}), ([], []))


class ScoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.accounts = social.load_accounts(accounts_file(self.tmp.name))
        self.sources = {s["id"]: s for s in FEEDS + self.accounts}

    def members(self, *ids):
        return [{"source_id": i} for i in ids]

    def test_observers_alone_are_unverified_and_need_support(self):
        score = lambda *ids, **more: credibility.score(self.members(*ids), self.sources, **more)
        one_known = score("bsky:anna.example")
        self.assertEqual((one_known["score"], one_known["factors"]["unverified"], one_known["level"]), (42, True, "low"))
        self.assertEqual(score("bsky:ben.example")["score"], 32)                               # one little-known observer: held back
        self.assertEqual(score("bsky:ben.example", "bsky:cho.example")["score"], 44)          # two independent ones: shown
        self.assertEqual(score("bsky:ben.example", "bsky:ben.example")["score"], 32)          # the same one twice is one voice
        self.assertEqual(score("bsky:anna.example", doubtful=True)["score"], 30)              # hearsay by its own words
        self.assertEqual(score("bsky:anna.example", "bsky:ben.example", "bsky:cho.example")["score"], credibility.UNVERIFIED_CAP)
        self.assertLess(credibility.UNVERIFIED_CAP, 55)                                        # never as high as a newsroom's report
        default = Settings(out_dir=Path(".")).unverified_min_score
        self.assertTrue(32 < default <= 42)

    def test_a_newsroom_decides_the_score_and_its_account_is_the_same_voice(self):
        feed_only = credibility.score(self.members("guardian-world"), self.sources)
        with_observers = credibility.score(self.members("guardian-world", "bsky:anna.example", "bsky:ben.example"), self.sources)
        self.assertEqual(with_observers["score"], feed_only["score"])
        self.assertNotIn("unverified", with_observers["factors"])
        self.assertEqual(with_observers["factors"]["observers"], 2)
        wire = credibility.score(self.members("bsky:wire.example"), self.sources)
        self.assertNotIn("unverified", wire["factors"])                                        # a wire service's own account is the wire service
        self.assertEqual(wire["factors"]["best_tier"], 1)
        shipped = {s["id"]: s for s in FEEDS + social.load_accounts(DATA_DIR / "social.json")}
        both = credibility.score(self.members("guardian-world", "bsky:theguardian.com"), shipped)
        self.assertEqual(both["factors"]["independent_sources"], 1)


class StoryTests(unittest.TestCase):
    """The whole news stage with posts from a folder and a stand-in for the AI."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.fixtures = self.root / "fixtures"
        (self.fixtures / "social").mkdir(parents=True)
        self.social = accounts_file(self.root)
        self.posts = {
            "anna.example": [post("anna.example", "a1", "Missile strike hits the harbour of Odesa, large fire visible from the city centre"),
                             post("anna.example", "a2", "I think the war coverage this week has been poor, a thread on why")],
            "ben.example": [post("ben.example", "b1", "Troops are said to be moving toward the border crossing, unconfirmed"),
                            post("ben.example", "b2", "Our new podcast about cooking is out now, listen wherever you like")],
            "cho.example": [post("cho.example", "c1", "Fire at Odesa harbour after a missile attack, video from residents")],
            "wire.example": [post("wire.example", "w1", "Ceasefire talks collapse as shelling resumes around Khartoum, officials say")],
        }
        self.write_posts()
        self.asked = []

    def write_posts(self):
        for handle, rows in self.posts.items():
            (self.fixtures / "social" / f"{handle}.json").write_text(json.dumps({"feed": rows}))

    def chat(self, settings, system, user):
        self.asked.append(user)
        rows = []
        for line in user.split("NEW ITEMS:")[1].strip().splitlines():
            n = int(line[1:line.index(":")])
            text = line.lower()
            if "odesa" in text:
                known = next((l.split(":")[0] for l in user.split("NEW ITEMS:")[0].splitlines() if l.startswith("S") and "odesa" in l.lower()), None)
                first = next((int(l[1:l.index(":")]) for l in user.split("NEW ITEMS:")[1].strip().splitlines() if "odesa" in l.lower()), n)
                rows.append({"n": n, "conflict": True, "countries": ["UA"], "urgent": True, "same_as": known or (None if first == n else f"N{first}")})
            elif "border crossing" in text:
                rows.append({"n": n, "conflict": True, "countries": ["UA"], "urgent": False, "same_as": None, "doubt": True})
            elif "khartoum" in text:
                rows.append({"n": n, "conflict": True, "countries": ["SD"], "urgent": True, "same_as": None})
            else:
                rows.append({"n": n, "conflict": False})
        return {"items": rows}

    def run_news(self, **more):
        settings = Settings(out_dir=self.root / "data", social_file=self.social, llm_base_url="http://x/v1", llm_api_key="k", llm_model="m", **more)
        report = stage_news(settings, self.fixtures, NOW, State(self.root / "state"), chat=self.chat, title_chat=lambda *a, **k: {"items": []})
        stories = json.loads((self.root / "data" / "stories.json").read_text())["stories"]
        alerts = json.loads((self.root / "data" / "alerts.json").read_text())["alerts"]
        return report, {s["title"][:24]: s for s in stories}, alerts

    def test_posts_become_stories_by_their_support(self):
        report, stories, alerts = self.run_news()
        self.assertEqual(report["social"]["accounts"], 4)
        self.assertEqual(report["social"]["posts"], 6)
        self.assertEqual(report["social"]["with_conflict_words"], 5)           # the cooking podcast never reaches the AI
        self.assertNotIn("podcast", self.asked[0])
        self.assertIn("[post] [Anna (Bluesky)]", self.asked[0])
        odesa = next(s for s in stories.values() if "Odesa" in s["title"] or "harbour" in s["title"])
        self.assertTrue(odesa["unverified"])
        self.assertEqual(sorted(s["name"] for s in odesa["sources"]), ["Anna (Bluesky)", "Cho (Bluesky)"])
        self.assertEqual(odesa["sources"][0]["social"], "bluesky")
        self.assertEqual(odesa["credibility"]["score"], credibility.UNVERIFIED_CAP)   # 20 + 2 x 12 + 10, held below a newsroom's
        self.assertEqual(odesa["priority"], "high")                             # urgent and two independent observers
        wire = next(s for s in stories.values() if "Khartoum" in s["title"])
        self.assertNotIn("unverified", wire)                                    # the wire service's account is the wire service
        self.assertEqual(len(stories), 2)                                       # Ben's hearsay alone (32 - 12) is held back
        self.assertEqual((report["social"]["unverified_shown"], report["social"]["unverified_held"]), (1, 1))
        said = {a["story_id"]: a for a in alerts}
        self.assertEqual(said[odesa["id"]].get("unverified"), True)
        self.assertEqual(said[odesa["id"]]["outlets"], 0)
        self.assertEqual(speech.alert_text({**said[odesa["id"]], "titles": {"ko": "오데사 항구에 미사일 공격"}}, "ko"), "미확인 소식. 오데사 항구에 미사일 공격.")
        self.assertTrue(speech.alert_text(said[odesa["id"]], "en").startswith("Unverified report. "))
        self.assertTrue(speech.story_text(odesa, "en").startswith("Unverified report. "))
        self.assertNotIn("outlets", speech.story_text(odesa, "en"))
        public = (self.root / "data" / "stories.json").read_text()
        self.assertNotIn("podcast", public)
        self.assertNotIn("border crossing", public)

    def test_a_newsroom_joining_makes_it_a_report_and_the_briefing_never_uses_unverified_ones(self):
        self.run_news()
        self.posts["wire.example"].append(post("wire.example", "w2", "Missile strike sets Odesa harbour on fire, Ukrainian officials say"))
        self.write_posts()
        _, stories, alerts = self.run_news()
        odesa = next(s for s in stories.values() if "Odesa" in s["title"])
        self.assertNotIn("unverified", odesa)
        self.assertEqual(odesa["credibility"]["factors"]["observers"], 2)
        self.assertEqual(odesa["title"], "Missile strike sets Odesa harbour on fire, Ukrainian officials say")   # the newsroom's words name it
        self.assertFalse([a for a in alerts if a.get("unverified")])
        # and back to posts only: nothing of it reaches the briefing writer
        self.posts["wire.example"].pop()
        self.write_posts()
        self.run_news()
        seen = []
        from renbode_pipeline import briefing, run as run_module
        original = briefing.build
        try:
            run_module.briefing_mod.build = lambda settings, stories, when=None: seen.extend(stories) or original(settings, stories, when)
            stage_briefing(Settings(out_dir=self.root / "data", social_file=self.social), None, NOW, State(self.root / "state"))
        finally:
            run_module.briefing_mod.build = original
        self.assertEqual([s["title"][:8] for s in seen], ["Ceasefir"])

    def test_without_ai_posts_are_not_shown_and_with_no_list_nothing_is_read(self):
        settings = Settings(out_dir=self.root / "data", social_file=self.social)
        stage_news(settings, self.fixtures, NOW, State(self.root / "state"))
        self.assertNotIn("bsky.app", (self.root / "data" / "stories.json").read_text())   # keyword rules never judge a post
        empty = accounts_file(self.root / "fixtures", [])
        report = stage_news(Settings(out_dir=self.root / "data", social_file=empty), self.fixtures, NOW, State(self.root / "state"))
        self.assertEqual(report["social"]["accounts"], 0)

    def test_links_are_taken_out_and_plain_non_reports_never_reach_the_ai(self):
        account = {"id": "bsky:wire.example", "handle": "wire.example", "langs": ["en"]}
        rows = [post("wire.example", "l1", "Austrian police investigate suspected arson attack on party headquarters reut.rs/3Ydlq3u"),
                post("wire.example", "l2", "Drone strike kills three near the border https://example.org/a?b=1 www.example.org/x")]
        self.assertEqual([i["title"] for i in social.parse_posts({"feed": rows}, account)],
                         ["Austrian police investigate suspected arson attack on party headquarters", "Drone strike kills three near the border"])
        for text in ("Nicola Jennings on the attack on Cuba – cartoon", "Our podcast on the war in Sudan is out", "In an interview with Kyiv Post, the artist talks about the war",
                     "Opinion: why the strikes on the port were a mistake", "What we know about the missile attack so far", "Watch live: the general speaks about the offensive"):
            self.assertFalse(social.is_report(text), text)
        self.assertTrue(social.is_report("Missile strike hits the harbour of Odesa, large fire visible"))
        self.posts["wire.example"].append(post("wire.example", "w9", "Cartoon of the day: the attack on the capital and the generals"))
        self.write_posts()
        report, _, _ = self.run_news()
        self.assertEqual(report["social"]["with_conflict_words"], 5)            # the cartoon is not counted and not sent
        self.assertFalse(any("Cartoon" in text for text in self.asked))

    def test_who_was_first_is_measured_by_arrival_here(self):
        report, _, _ = self.run_news()
        self.assertEqual(report["social"]["lead"], {"stories_with_both": 0, "post_first": 0, "median_minutes": None})
        global NOW
        earlier, NOW = NOW, NOW + timedelta(minutes=30)
        try:
            # half an hour later a feed carries the Odesa strike that the observers posted first
            feed = (FIXTURES_DIR / "guardian-world.xml").read_text()
            item = "<item><title>Missile strike on Odesa harbour, port on fire</title><link>https://example.org/odesa</link><pubDate>" \
                   + NOW.strftime("%a, %d %b %Y %H:%M:%S GMT") + "</pubDate></item></channel>"
            (self.fixtures / "guardian-world.xml").write_text(feed.replace("</channel>", item, 1))
            report, stories, _ = self.run_news()
        finally:
            NOW = earlier
        odesa = next(s for s in stories.values() if "Odesa" in s["title"])
        self.assertNotIn("unverified", odesa)
        self.assertEqual(report["social"]["lead"], {"stories_with_both": 1, "post_first": 1, "median_minutes": 30})

    def test_the_accounts_are_asked_every_few_minutes_not_at_every_run(self):
        from unittest import mock

        asked = []

        def getter(method, params, timeout):
            asked.append(params["actor"])
            return {"feed": [post(params["actor"], "t1", f"Drone attack reported near the border by {params['actor']}")]}

        settings = Settings(out_dir=self.root / "data", social_file=self.social)
        state = State(self.root / "state")
        with mock.patch("renbode_pipeline.run.fetch_all", return_value=([], [])):
            for minute, expected in ((0, 4), (3, 4), (6, 4), (9, 8), (12, 8)):
                report = stage_news(settings, None, NOW + timedelta(minutes=minute), state, social_getter=getter)
                self.assertEqual(len(asked), expected, minute)
                self.assertEqual(report["social"]["posts"], 4)        # between two readings the remembered posts stand

    def test_the_threshold_is_a_setting(self):
        _, stories, _ = self.run_news(unverified_min_score=60)
        self.assertEqual([s for s in stories.values() if s.get("unverified")], [])


if __name__ == "__main__":
    unittest.main()
