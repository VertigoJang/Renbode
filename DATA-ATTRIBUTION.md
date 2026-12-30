# Data attribution

Renbode's code is AGPL-3.0-only (see `LICENSE`). The data it shows belongs to others:

| Data | Source | Terms |
|---|---|---|
| Headlines and links | Each publisher's public RSS feed (`pipeline/data/feeds.json`) | Headline, link and publisher name only; articles are never copied |
| Military aircraft positions | adsb.lol | ODbL 1.0 — show "adsb.lol (ODbL)" |
| Country names, coordinates, codes | mledoze/countries | ODbL 1.0 |
| Country borders on the globe | Natural Earth via `world-atlas` | Public domain / ISC |
| Satellite picture of the globe | NASA Earth Observatory, Blue Marble (shaded relief and bathymetry), as map tiles from the npm package `@freetiler/nasa-bluemarble` (MIT) | NASA imagery is free to use; credit "NASA Earth Observatory" |
| City lights at night | NASA Earth Observatory, "Earth at Night" composite, from the npm package `earth-visualization` (MIT) | NASA imagery is free to use; credit "NASA Earth Observatory" |
| Typeface | Pretendard (npm package `pretendard`) | SIL Open Font License 1.1 |
| Map engine | MapLibre GL JS | BSD-3-Clause |

Changes made to the imagery: the night lights were reduced to brightness only and re-projected (`web/scripts/make-earth-assets.py`); the app darkens the day picture on the night side and adds the lights there according to the position of the sun. The terminal version draws its globe from Natural Earth coast and border lines packed into `terminal/renbode_tui.py` (`web/scripts/make-terminal-lines.mjs`).

Changes made to the country data: reduced to the fields the app uses; the Korean name of KP was changed from "조선" to "북한".

Do not remove the attribution shown in the app.
