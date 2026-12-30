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
                # Optional fields: present only when the source knows them.
                "category": row.get("category") or "",
                "description": row.get("desc") or "",
                "operator": row.get("ownOp") or "",
            }
        )
    return planes


TRACK_POINTS = 14        # positions kept per aircraft
TRACK_MINUTES = 25       # an aircraft not heard for this long loses its trail
TRACK_MIN_MOVE = 0.01    # degrees; smaller moves (parked, hovering) add no point


def add_tracks(planes: list[dict], memory: dict, now: datetime) -> dict:
    """Give each aircraft the path it was seen flying, from positions remembered across runs.

    `memory` maps hex -> [[lon, lat, unix time], ...] and is updated in place. The trail is what
    this server recorded minute by minute, not something the source supplies.
    """
    stamp = int(now.timestamp())
    oldest = stamp - TRACK_MINUTES * 60
    for plane in planes:
        age = plane.get("position_age_s")
        seen = stamp - int(age) if isinstance(age, (int, float)) and 0 <= age < 3600 else stamp
        trail = [p for p in memory.get(plane["hex"], []) if p[2] >= oldest]
        last = trail[-1] if trail else None
        moved = last is None or abs(last[0] - plane["lon"]) + abs(last[1] - plane["lat"]) >= TRACK_MIN_MOVE
        if moved and (last is None or seen > last[2]):
            trail.append([plane["lon"], plane["lat"], seen])
        trail = trail[-TRACK_POINTS:]
        memory[plane["hex"]] = trail
        plane["track"] = [[p[0], p[1]] for p in trail]
        plane["position_time"] = datetime.fromtimestamp(seen, timezone.utc).isoformat()
    current = {plane["hex"] for plane in planes}
    for key in [k for k, trail in memory.items() if k not in current and (not trail or trail[-1][2] < oldest)]:
        del memory[key]
    return memory


def snapshot(timeout: int = 20) -> dict:
    payload = json.loads(http_get(ADSB_LOL_MIL, timeout, "application/json"))
    if not isinstance(payload, dict):
        raise ValueError("aircraft source did not return an object")
    return {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "attribution": ATTRIBUTION,
        "note": "Only aircraft that broadcast their position appear. An empty sky proves nothing.",
        "received": len(payload.get("ac") or []),  # how many the source listed, with or without a position
        "aircraft": parse(payload),
    }
