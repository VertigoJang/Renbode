# SPDX-License-Identifier: AGPL-3.0-only
"""Daily market figures. Offline: the small files in tests/fixtures/markets."""
import io
import json
import os
import tempfile
import unittest
import urllib.error
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

os.environ["RENBODE_SOCIAL_FILE"] = os.devnull

from renbode_pipeline import markets
from renbode_pipeline.config import Settings
from renbode_pipeline.run import State, stage_markets

NOW = datetime(2026, 12, 31, 3, 0, tzinfo=timezone.utc)
FIXTURES = Path(__file__).parent / "fixtures"
KEY = "s3cret-key-never-shown"


def from_files(url, params=None):
    folder = FIXTURES / "markets"
    if url == markets.FRED_URL:
        return (folder / f"fred-{dict(params)['series_id']}.json").read_bytes()
    if url.startswith(markets.ECOS_URL):
        return (folder / f"ecos-{url.rsplit('/', 1)[1]}.json").read_bytes()
    if url in (markets.NBP_GOLD, markets.NBP_USD):
        return (folder / ("nbp-gold.json" if url == markets.NBP_GOLD else "nbp-usd.json")).read_bytes()
    return (folder / {markets.EIA_OIL: "eia-oil.json", markets.EIA_GAS: "eia-gas.json", markets.ECB_URL: "ecb.xml"}[url]).read_bytes()


class MarketTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.state = State(self.root / "state")

    def run_stage(self, fetch=from_files, fred=KEY, eia=KEY, ecos=KEY):
        settings = Settings(out_dir=self.root / "data")
        settings.fred_key, settings.eia_key, settings.ecos_key = fred, eia, ecos
        report = stage_markets(settings, None, NOW, self.state, fetch=fetch)
        return report, json.loads((self.root / "data" / "markets.json").read_text())

    def test_every_figure_has_its_day_its_change_and_its_source(self):
        report, doc = self.run_stage()
        self.assertEqual((report["read"], report["shown"], report["errors"]), (20, 20, {}))
        self.assertEqual([group["id"] for group in doc["groups"]], ["indices", "volatility", "energy", "rates", "fx"])
        rows = {item["id"]: item for group in doc["groups"] for item in group["items"]}
        sp = rows["SP500"]
        self.assertEqual((sp["date"], sp["value"], sp["source"]), ("2026-12-29", 6852.34, "fred"))
        self.assertEqual(sp["change"], round((6852.34 - 6840.0) / 6840.0 * 100, 2))   # against the day before; the day written "." is left out
        self.assertEqual(len(sp["series"]), 4)
        self.assertEqual(set(doc["sources"]), {"fred", "eia", "nbp", "ecos", "ecb"})
        gold = rows["GOLD"]                                                            # zloty a gram and zloty a dollar of the same day
        self.assertEqual((gold["date"], gold["unit"], gold["source"]), ("2026-12-30", "$/oz", "nbp"))
        self.assertAlmostEqual(gold["value"], 507.90 * 31.1034768 / 3.6050, places=2)
        self.assertEqual(len(gold["series"]), 4)                                       # the day without a dollar rate is left out
        self.assertEqual([item["id"] for item in doc["groups"][0]["items"]], ["SP500", "NASDAQCOM", "DJIA", "NIKKEI225", "KOSPI", "KOSDAQ"])
        self.assertEqual((rows["KOSPI"]["date"], rows["KOSPI"]["value"], rows["KOSPI"]["source"]), ("2026-12-30", 5290.34, "ecos"))
        self.assertIn("FRED", doc["sources"]["fred"]["notice"])                        # the notice FRED asks for travels with the figures
        self.assertTrue(all("error" not in source for source in doc["sources"].values()))

    def test_each_oil_and_gas_series_is_asked_for_alone(self):
        asked = []

        def fetch(url, params=None):
            if url in (markets.EIA_OIL, markets.EIA_GAS):
                asked.append([value for name, value in params if name == "facets[series][]"])
            return from_files(url, params)
        self.run_stage(fetch=fetch)
        self.assertEqual(asked, [["RBRTE"], ["RWTC"], ["RNGWHHD"]])

    def test_without_keys_the_exchange_rates_are_still_shown(self):
        report, doc = self.run_stage(fred="", eia="", ecos="")
        self.assertEqual(report["errors"], {"fred": "no key", "eia": "no key", "ecos": "no key"})
        self.assertEqual([group["id"] for group in doc["groups"]], ["energy", "fx"])     # gold and exchange rates need no key
        self.assertEqual(set(doc["sources"]), {"nbp", "ecb"})

    def test_a_source_that_is_away_keeps_its_last_figures_and_is_marked(self):
        self.run_stage()

        def fetch(url, params=None):
            if url == markets.EIA_OIL:
                raise TimeoutError
            if url.startswith(markets.ECOS_URL):
                self.assertIn(KEY, url)                                               # the Bank of Korea wants the key in the path
                return json.dumps({"RESULT": {"CODE": "INFO-100", "MESSAGE": f"wrong key {KEY}"}}).encode()
            if url == markets.FRED_URL:
                raise urllib.error.HTTPError(f"{url}?api_key={KEY}", 403, f"Forbidden {KEY}", {}, io.BytesIO(b""))
            return from_files(url, params)
        report, doc = self.run_stage(fetch=fetch)
        self.assertEqual(report["shown"], 20)                                          # nothing left the page
        self.assertEqual(report["errors"]["ecos:KOSPI"], "INFO-100")                   # the Bank's code, not its sentence
        self.assertEqual(report["errors"]["eia:RBRTE"], "TimeoutError")
        self.assertEqual(report["errors"]["fred:SP500"], "HTTP 403")
        self.assertTrue(doc["sources"]["fred"]["error"] and doc["sources"]["eia"]["error"])
        self.assertNotIn("error", doc["sources"]["ecb"])
        # The key is in neither the report nor the public file nor what is kept between runs.
        kept = (self.root / "state" / "markets.json").read_text()
        self.assertNotIn(KEY, json.dumps(report) + json.dumps(doc) + kept)

    def test_a_slow_source_is_asked_once_more_and_a_refusing_one_is_not(self):
        class Reply(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *_):
                return False
        calls = []

        def slow_then_fine(request, timeout=0):
            calls.append(request.full_url)
            if len(calls) == 1:
                raise TimeoutError
            return Reply(b"ok")
        with mock.patch("urllib.request.urlopen", slow_then_fine):
            self.assertEqual(markets.get("https://example.org/x", {"a": "b"}), b"ok")
        self.assertEqual(calls, ["https://example.org/x?a=b"] * 2)
        calls.clear()

        def refuses(request, timeout=0):
            calls.append(request.full_url)
            raise urllib.error.HTTPError(request.full_url, 429, "Too Many", {}, io.BytesIO(b""))
        with mock.patch("urllib.request.urlopen", refuses), self.assertRaises(urllib.error.HTTPError):
            markets.get("https://example.org/x")
        self.assertEqual(len(calls), 1)

    def test_rates_against_the_dollar_come_from_the_euro_rates(self):
        per_euro = {"USD": [("2026-12-29", 1.06), ("2026-12-30", 1.05)], "KRW": [("2026-12-29", 1400.0), ("2026-12-30", 1410.0)]}
        won = markets.fx_rows(per_euro, "KRW", False)
        self.assertEqual([day for day, _ in won], ["2026-12-29", "2026-12-30"])
        self.assertAlmostEqual(won[-1][1], 1410.0 / 1.05)
        euro = markets.fx_rows(per_euro, "EUR", True)
        self.assertAlmostEqual(euro[-1][1], 1.05)


if __name__ == "__main__":
    unittest.main()
