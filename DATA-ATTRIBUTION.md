# Data attribution

Renbode's code is AGPL-3.0-only (see `LICENSE`). The data it shows belongs to others:

| Data | Source | Terms |
|---|---|---|
| Headlines and links | Each publisher's public RSS feed (`pipeline/data/feeds.json`) | Headline, link and publisher name only; articles are never copied. The feed's own short description of an item is read by the AI steps on the server (labelling, writing the briefing) and is kept in the server's working folder; it is not in the files the app serves |
| Military aircraft positions | adsb.lol | ODbL 1.0 — show "adsb.lol (ODbL)" |
| Posts of listed Bluesky accounts | Bluesky's public reading service (`public.api.bsky.app`), only for the accounts in `pipeline/data/social.json` | A post's text (shortened, links removed), its address, its time and its writer's name; the post belongs to its writer. No search and no collection beyond the list |
| Travel advice and steps about embassy staff | U.S. Department of State (travel.state.gov), UK Foreign, Commonwealth & Development Office (GOV.UK), German Federal Foreign Office (open data), Global Affairs Canada (travel.gc.ca) | U.S. government work; Open Government Licence v3.0 (UK); the German and Canadian open-data terms. Only the level, the date, a link, and steps found in the wording are kept; the texts are not copied |
| Share indices, VIX, U.S. 10-year yield, dollar index (daily values) | FRED®, Federal Reserve Bank of St. Louis (`api.stlouisfed.org`) | FRED API terms: show "This product uses the FRED® API but is not endorsed or certified by the Federal Reserve Bank of St. Louis." The index values belong to their owners (S&P Dow Jones Indices LLC, Nasdaq, Nikkei Inc., Cboe) and are shown here as FRED publishes them, for non-commercial use; a commercial service would need the owners' permission |
| Gold (daily values) | Narodowy Bank Polski, public Web API (`api.nbp.pl`): price of one gram of pure gold calculated at NBP, and NBP's dollar rate of the same day | Public API without a key; cite NBP. Dollars an ounce are computed here, they are not a figure NBP publishes |
| KOSPI and KOSDAQ (daily values) | Bank of Korea, Economic Statistics System (ECOS) open API (`ecos.bok.or.kr`) | Listed on data.go.kr with no restriction on the scope of use; cite the Bank of Korea (ECOS). The index values originate from Korea Exchange |
| Oil and gas spot and futures prices (daily values) | U.S. Energy Information Administration, open data API (`api.eia.gov`) | U.S. government work; cite EIA as the source |
| Exchange rates | European Central Bank, euro foreign exchange reference rates | Free reuse with the source named. Rates against the dollar are computed here from the euro rates; they are reference rates of one moment a day, not trading prices |
| Country outlines for the terminal globe (`pipeline/data/shapes.json`) | Natural Earth 1:110m, through the world-atlas package | Public domain |
| Country names, coordinates, codes | mledoze/countries | ODbL 1.0 |
| Country borders on the globe | Natural Earth via `world-atlas` | Public domain / ISC |
| Satellite picture of the globe | NASA Earth Observatory, Blue Marble (shaded relief and bathymetry), as map tiles from the npm package `@freetiler/nasa-bluemarble` (MIT) | NASA imagery is free to use; credit "NASA Earth Observatory" |
| City lights at night | NASA Earth Observatory, "Earth at Night" composite, from the npm package `earth-visualization` (MIT) | NASA imagery is free to use; credit "NASA Earth Observatory" |
| Typeface | Pretendard (npm package `pretendard`) | SIL Open Font License 1.1 |
| Map engine | MapLibre GL JS | BSD-3-Clause |
| Spoken alerts made on the server (optional) | Supertonic 3 by Supertone: the `supertonic` package and its model, fetched by `pipeline/deploy/install-voice.sh` | Code MIT; model weights BigScience OpenRAIL-M |
| Spoken alerts, Gemini voice (optional) | Google's speech model through the Gemini API | Google's API terms |

Changes made to the imagery: the night lights were reduced to brightness only and re-projected (`web/scripts/make-earth-assets.py`); the app darkens the day picture on the night side and adds the lights there according to the position of the sun. The terminal version draws its globe from Natural Earth coast and border lines packed into `terminal/renbode_tui.py` (`web/scripts/make-terminal-lines.mjs`).

Changes made to the country data: reduced to the fields the app uses; the Korean name of KP was changed from "조선" to "북한".

Speech made on the server is machine-made, and the app says so where a server voice is chosen. The OpenRAIL-M licence of the Supertonic 3 model requires that, and forbids among other things using the speech to impersonate a person or to deceive; whoever runs a server with these voices takes on those terms.

The mark (a runner carrying the globe, `web/public/icons/icon.svg`) was drawn for Renbode by its author; the app icons and the small picture in the terminal version are made from it.

Do not remove the attribution shown in the app.
