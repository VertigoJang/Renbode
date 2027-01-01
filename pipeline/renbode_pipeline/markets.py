# SPDX-License-Identifier: AGPL-3.0-only
"""How markets stand: share indices, the volatility index, oil and gas, interest and the dollar,
and exchange rates. Daily values, not live prices: every figure carries the day it is from.

Three sources, each with its own terms:
  FRED   Federal Reserve Bank of St. Louis (needs a free key). Share indices and the VIX there
         belong to their owners (S&P Dow Jones Indices, Nasdaq, Nikkei, Cboe); FRED's terms
         require the notice in SOURCES["fred"]["notice"] to be shown.
  EIA    U.S. Energy Information Administration (needs a free key). U.S. government data.
  ECB    European Central Bank reference rates (no key). Rates are per euro; the pairs shown
         here against the dollar are worked out from them.

A key is put into the address only when the request is made and never into a report: an
error is recorded by its kind and its HTTP code alone.
"""
from __future__ import annotations

import json
import urllib.error
from datetime import timedelta
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

from .config import USER_AGENT

SOURCES = {
    "fred": {"name": "FRED, Federal Reserve Bank of St. Louis", "url": "https://fred.stlouisfed.org/",
             "notice": "This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis."},
    "eia": {"name": "U.S. Energy Information Administration (EIA)", "url": "https://www.eia.gov/opendata/"},
    "nbp": {"name": "Narodowy Bank Polski (NBP), gold price calculated at NBP", "url": "https://api.nbp.pl/en.html"},
    "ecos": {"name": "Bank of Korea, Economic Statistics System (ECOS)", "url": "https://ecos.bok.or.kr/"},
    "ecb": {"name": "European Central Bank, euro foreign exchange reference rates", "url": "https://www.ecb.europa.eu/stats/policy_and_exchange_rates/euro_reference_exchange_rates/"},
}
FRED_URL = "https://api.stlouisfed.org/fred/series/observations"
EIA_OIL = "https://api.eia.gov/v2/petroleum/pri/spt/data/"
EIA_GAS = "https://api.eia.gov/v2/natural-gas/pri/fut/data/"
ECB_URL = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist-90d.xml"

# The Polish central bank publishes, every working day, the price of a gram of pure gold in zloty and its
# dollar rate. No key. Dollars an ounce are worked out here from the two figures of the same day.
NBP_GOLD = "https://api.nbp.pl/api/cenyzlota/last/40/"
NBP_USD = "https://api.nbp.pl/api/exchangerates/rates/a/usd/last/40/"
GRAMS_PER_TROY_OUNCE = 31.1034768

ECOS_URL = "https://ecos.bok.or.kr/api/StatisticSearch"
ECOS_TABLE = "802Y001"   # 1.5.1.1. stock market (daily)
# (group, id, name, unit, digits, item code in the table)
ECOS_SERIES = [("indices", "KOSPI", "KOSPI", "", 2, "0001000"), ("indices", "KOSDAQ", "KOSDAQ", "", 2, "0089000")]
ORDER = ["SP500", "NASDAQCOM", "DJIA", "NIKKEI225", "KOSPI", "KOSDAQ", "VIXCLS", "RBRTE", "RWTC", "RNGWHHD", "GOLD", "DGS10", "DTWEXBGS"]

# (group, id, name, unit, digits). Names are the instruments' own names and are not translated.
FRED_SERIES = [
    ("indices", "SP500", "S&P 500", "", 2), ("indices", "NASDAQCOM", "Nasdaq", "", 2),
    ("indices", "DJIA", "Dow Jones", "", 2), ("indices", "NIKKEI225", "Nikkei 225", "", 2),
    ("volatility", "VIXCLS", "VIX", "", 2),
    ("rates", "DGS10", "US 10Y yield", "%", 2), ("rates", "DTWEXBGS", "Dollar index", "", 2),
]
EIA_SERIES = [
    ("energy", "RBRTE", "Brent", "$/bbl", 2, EIA_OIL), ("energy", "RWTC", "WTI", "$/bbl", 2, EIA_OIL),
    ("energy", "RNGWHHD", "Henry Hub", "$/MMBtu", 2, EIA_GAS),
]
# Currency pairs against the dollar: (id, name, the ECB's code, True when quoted as dollars per unit).
FX_PAIRS = [
    ("USDKRW", "USD/KRW", "KRW", False, 1), ("USDJPY", "USD/JPY", "JPY", False, 2), ("EURUSD", "EUR/USD", "EUR", True, 4),
    ("USDCNY", "USD/CNY", "CNY", False, 4), ("USDILS", "USD/ILS", "ILS", False, 4), ("USDTRY", "USD/TRY", "TRY", False, 3),
    ("USDCHF", "USD/CHF", "CHF", False, 4),
]
GROUPS = ["indices", "volatility", "energy", "rates", "fx"]
KEEP = 30  # days of each series kept for the small chart


def get(url: str, params: dict | list | None = None, timeout: float = 40) -> bytes:
    """One answer. A source that is slow or cut off is asked once more; one that refuses is not."""
    if params:
        url = url + "?" + urllib.parse.urlencode(params)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "*/*"})
    for last in (False, True):
        try:
            with urllib.request.urlopen(request, timeout=timeout) as reply:  # noqa: S310 (fixed https addresses)
                return reply.read(3_000_000)
        except urllib.error.HTTPError:
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            if last:
                raise
    raise TimeoutError


def problem(exc: BaseException) -> str:
    """An error as its kind and HTTP code only: its text could repeat the address, and with it a key."""
    return f"HTTP {exc.code}" if isinstance(exc, urllib.error.HTTPError) else type(exc).__name__


def _item(group: str, ident: str, name: str, unit: str, digits: int, source: str, rows: list[tuple[str, float]]) -> dict | None:
    """rows are (day, value), oldest first. The change is against the day before in the series."""
    rows = sorted({day: value for day, value in rows}.items())[-KEEP:]
    if not rows:
        return None
    day, value = rows[-1]
    change = None
    if len(rows) >= 2 and rows[-2][1]:
        change = round((value - rows[-2][1]) / abs(rows[-2][1]) * 100, 2)
    return {"id": ident, "group": group, "name": name, "unit": unit, "digits": digits, "source": source,
            "date": day, "value": round(value, digits + 2), "change": change,
            "series": [round(v, digits + 2) for _, v in rows]}


def parse_fred(body: bytes) -> list[tuple[str, float]]:
    rows = []
    for row in json.loads(body).get("observations", []):
        try:
            rows.append((str(row["date"])[:10], float(row["value"])))
        except (KeyError, TypeError, ValueError):
            continue  # a day without a value is written as "."
    return rows


def parse_eia(body: bytes) -> dict[str, list[tuple[str, float]]]:
    found: dict[str, list[tuple[str, float]]] = {}
    for row in json.loads(body).get("response", {}).get("data", []):
        try:
            found.setdefault(str(row["series"]), []).append((str(row["period"])[:10], float(row["value"])))
        except (KeyError, TypeError, ValueError):
            continue
    return found


def parse_nbp(gold: bytes, dollar: bytes) -> list[tuple[str, float]]:
    """Dollars a troy ounce for every day that has both a gold price and a dollar rate."""
    rate = {}
    for row in json.loads(dollar).get("rates", []):
        try:
            rate[str(row["effectiveDate"])] = float(row["mid"])
        except (KeyError, TypeError, ValueError):
            continue
    rows = []
    for row in json.loads(gold):
        try:
            day, zloty = str(row["data"]), float(row["cena"])
        except (KeyError, TypeError, ValueError):
            continue
        if rate.get(day, 0) > 0:
            rows.append((day, zloty * GRAMS_PER_TROY_OUNCE / rate[day]))
    return sorted(rows)


def ecos_address(key: str, item: str, today) -> str:
    """The Bank of Korea puts everything in the path, the key too: this address is never written anywhere."""
    start = (today - timedelta(days=75)).strftime("%Y%m%d")
    return f"{ECOS_URL}/{urllib.parse.quote(key, safe='')}/json/en/1/60/{ECOS_TABLE}/D/{start}/{today.strftime('%Y%m%d')}/{item}"


def parse_ecos(body: bytes) -> list[tuple[str, float]]:
    """Rows as (day, value). An answer that is a message instead (a wrong key, no data) raises
    ValueError with the Bank's own code, such as INFO-100."""
    doc = json.loads(body)
    if "StatisticSearch" not in doc:
        raise ValueError(str((doc.get("RESULT") or {}).get("CODE", "no rows"))[:20])
    rows = []
    for row in doc["StatisticSearch"].get("row", []):
        try:
            day = str(row["TIME"])
            rows.append((f"{day[:4]}-{day[4:6]}-{day[6:8]}", float(row["DATA_VALUE"])))
        except (KeyError, TypeError, ValueError):
            continue
    return rows


def parse_ecb(body: bytes) -> dict[str, list[tuple[str, float]]]:
    """{currency: [(day, units of it per euro)]}."""
    head = body[:4096].upper()
    if b"<!DOCTYPE" in head or b"<!ENTITY" in head:
        raise ValueError("document declares a DOCTYPE/ENTITY; refused")
    found: dict[str, list[tuple[str, float]]] = {}
    for day in ET.fromstring(body).iter("{http://www.ecb.int/vocabulary/2002-08-01/eurofxref}Cube"):
        when = day.attrib.get("time")
        if not when:
            continue
        for rate in day:
            try:
                found.setdefault(rate.attrib["currency"], []).append((when[:10], float(rate.attrib["rate"])))
            except (KeyError, ValueError):
                continue
    return found


def fx_rows(per_euro: dict[str, list[tuple[str, float]]], code: str, dollars_per_unit: bool) -> list[tuple[str, float]]:
    """A pair against the dollar from the euro rates of the same day."""
    dollars = dict(per_euro.get("USD", []))
    if code == "EUR":
        return sorted(dollars.items())
    rows = []
    for day, units in per_euro.get(code, []):
        if day in dollars and dollars[day] and units:
            per_dollar = units / dollars[day]
            rows.append((day, 1 / per_dollar if dollars_per_unit else per_dollar))
    return rows


def read_all(fred_key: str, eia_key: str, fetch=get, ecos_key: str = "", today=None) -> tuple[list[dict], dict[str, str]]:
    """Every figure that could be read, and for each source that failed, why. A source without
    its key is left out and named as "no key"."""
    items: list[dict] = []
    errors: dict[str, str] = {}
    if fred_key:
        for group, ident, name, unit, digits in FRED_SERIES:
            try:
                rows = parse_fred(fetch(FRED_URL, {"series_id": ident, "api_key": fred_key, "file_type": "json", "sort_order": "desc", "limit": "45"}))
                item = _item(group, ident, name, unit, digits, "fred", rows)
                if item:
                    items.append(item)
                else:
                    errors[f"fred:{ident}"] = "no values"
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
                errors[f"fred:{ident}"] = problem(exc)
    else:
        errors["fred"] = "no key"
    if eia_key:
        # One series a request: an answer with several series was slow enough to time out.
        for entry in EIA_SERIES:
            url, wanted = entry[5], [entry]
            params = [("api_key", eia_key), ("frequency", "daily"), ("data[0]", "value"), ("sort[0][column]", "period"),
                      ("sort[0][direction]", "desc"), ("length", str(45 * len(wanted)))] + [("facets[series][]", entry[1]) for entry in wanted]
            try:
                by_series = parse_eia(fetch(url, params))
                for group, ident, name, unit, digits, _ in wanted:
                    item = _item(group, ident, name, unit, digits, "eia", by_series.get(ident, []))
                    if item:
                        items.append(item)
                    else:
                        errors[f"eia:{ident}"] = "no values"
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
                errors[f"eia:{entry[1]}"] = problem(exc)
    else:
        errors["eia"] = "no key"
    try:
        item = _item("energy", "GOLD", "Gold", "$/oz", 2, "nbp", parse_nbp(fetch(NBP_GOLD, {"format": "json"}), fetch(NBP_USD, {"format": "json"})))
        if item:
            items.append(item)
        else:
            errors["nbp"] = "no values"
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
        errors["nbp"] = problem(exc)
    if ecos_key and today:
        for group, ident, name, unit, digits, code in ECOS_SERIES:
            try:
                item = _item(group, ident, name, unit, digits, "ecos", parse_ecos(fetch(ecos_address(ecos_key, code, today))))
                if item:
                    items.append(item)
                else:
                    errors[f"ecos:{ident}"] = "no values"
            except ValueError as exc:
                # parse_ecos names the Bank's code; anything else is named by its kind only
                errors[f"ecos:{ident}"] = str(exc) if str(exc).startswith(("INFO-", "ERROR-")) else type(exc).__name__
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, KeyError, AttributeError, TypeError) as exc:
                errors[f"ecos:{ident}"] = problem(exc)
    else:
        errors["ecos"] = "no key"
    try:
        per_euro = parse_ecb(fetch(ECB_URL))
        for ident, name, code, dollars_per_unit, digits in FX_PAIRS:
            item = _item("fx", ident, name, "", digits, "ecb", fx_rows(per_euro, code, dollars_per_unit))
            if item:
                items.append(item)
    except (urllib.error.URLError, TimeoutError, ConnectionError, OSError, ValueError, ET.ParseError, KeyError, AttributeError, TypeError) as exc:
        errors["ecb"] = problem(exc)
    return items, errors


def publish(items: list[dict], remembered: dict[str, dict], errors: dict[str, str], now_iso: str) -> dict:
    """The public file. A figure that could not be read this time keeps its last value (with its
    own date), so one source being away does not empty the page."""
    for item in items:
        remembered[item["id"]] = item
    order = {ident: place for place, ident in enumerate(ORDER + [p[0] for p in FX_PAIRS])}
    shown = sorted((item for ident, item in remembered.items() if ident in order), key=lambda item: order[item["id"]])
    used = {item["source"] for item in shown}
    return {
        "generated_at": now_iso,
        "groups": [{"id": group, "items": [item for item in shown if item["group"] == group]} for group in GROUPS
                   if any(item["group"] == group for item in shown)],
        "sources": {key: {**info, **({"error": True} if any(name == key or name.startswith(key + ":") for name in errors if errors[name] != "no key") else {})}
                    for key, info in SOURCES.items() if key in used},
    }
