# SPDX-License-Identifier: AGPL-3.0-only
"""Military aircraft positions from adsb.lol (data licence: ODbL, attribution required)."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from .fetch import http_get

ADSB_LOL_MIL = "https://api.adsb.lol/v2/mil"
ATTRIBUTION = "adsb.lol (ODbL)"


def parse(payload: dict) -> list[dict]:
    """Keep aircraft that broadcast a position. Fields follow the readsb JSON format."""
    planes = []
    for row in payload.get("ac") or []:
        lat, lon = row.get("lat"), row.get("lon")
        if not isinstance(lat, (int, float)) or not isinstance(lon, (int, float)):
            continue
        altitude = row.get("alt_baro")
        planes.append(
            {
                "hex": str(row.get("hex", "")).strip("~"),
                "callsign": str(row.get("flight") or "").strip(),
                "registration": row.get("r") or "",
                "type": row.get("t") or "",
                "lat": round(lat, 4),
                "lon": round(lon, 4),
                "altitude_ft": altitude if isinstance(altitude, (int, float)) else None,
                "on_ground": altitude == "ground",
                "speed_kt": row.get("gs"),
                "heading": row.get("track"),
                "position_age_s": row.get("seen_pos"),
                "emergency": row.get("emergency") if row.get("emergency") not in (None, "none") else None,
            }
        )
    return planes


def snapshot(timeout: int = 20) -> dict:
    payload = json.loads(http_get(ADSB_LOL_MIL, timeout, "application/json"))
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "attribution": ATTRIBUTION,
        "note": "Only aircraft that broadcast their position appear. An empty sky proves nothing.",
        "received": len(payload.get("ac") or []),  # how many the source listed, with or without a position
        "aircraft": parse(payload),
    }
