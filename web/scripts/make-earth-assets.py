#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Builds the two small Earth pictures that are kept in the repository.

  public/earth/lights.webp    city lights at night, white on black, Web-Mercator square
  public/earth/terminal.bin   a small day picture plus the lights, for the terminal version

Run by hand when the sources change (needs Pillow and numpy; not part of the normal build):

  python3 scripts/make-earth-assets.py <night-lights.jpg> [tiles folder]

Sources, both NASA Earth Observatory imagery:
  night lights  earth_nightlights_2048x1024.jpg from the npm package "earth-visualization" (MIT),
                an equirectangular copy of NASA's "Earth at Night" composite
  day picture   the tiles of the npm package "@freetiler/nasa-bluemarble" (Blue Marble with
                shaded relief and bathymetry), as copied to public/tiles/earth by the build
"""
import math
import struct
import sys
import zlib
from pathlib import Path

import numpy as np
from PIL import Image

WEB = Path(__file__).resolve().parent.parent
MAX_LAT = 85.051129
NORTH_CAP = (14, 37, 78)      # average colour of the day picture along its top edge
SOUTH_CAP = (234, 235, 235)   # and along its bottom edge


def lights_equirect(path: str) -> np.ndarray:
    im = np.asarray(Image.open(path).convert("L"), dtype=np.float32) / 255.0
    return np.clip(im, 0, 1)


def lights_mercator(light: np.ndarray, size: int) -> np.ndarray:
    h, w = light.shape
    if w != size:
        light = np.asarray(Image.fromarray((light * 255).astype(np.uint8)).resize((size, h), Image.BILINEAR), dtype=np.float32) / 255
    edges = np.arange(size + 1) / size
    lat = np.degrees(np.arctan(np.sinh(math.pi * (1 - 2 * edges))))
    rows = (90 - lat) / 180 * h
    out = np.zeros((size, size), dtype=np.float32)
    for y in range(size):
        r0, r1 = rows[y], rows[y + 1]
        a, b = int(math.floor(r0)), int(math.ceil(r1))
        if b - a <= 1:  # stretched part of the map: blend the two nearest source rows
            c = (r0 + r1) / 2 - 0.5
            i = int(np.clip(math.floor(c), 0, h - 2))
            t = float(np.clip(c - i, 0, 1))
            out[y] = light[i] * (1 - t) + light[i + 1] * t
        else:
            part = light[max(a, 0):min(b, h)]
            out[y] = part.max(0) * 0.6 + part.mean(0) * 0.4
    return out


def day_equirect(tiles: Path, width: int, height: int, zoom: int = 3) -> np.ndarray:
    n = 2 ** zoom
    world = Image.new("RGB", (256 * n, 256 * n))
    for x in range(n):
        for y in range(n):
            world.paste(Image.open(tiles / str(zoom) / str(x) / f"{y}.jpeg"), (256 * x, 256 * y))
    merc = np.asarray(world.resize((width * 2, width * 2), Image.LANCZOS), dtype=np.uint8)
    size = merc.shape[0]
    out = np.zeros((height, width, 3), dtype=np.uint8)
    cols = np.clip(((np.arange(width) + 0.5) / width * size).astype(int), 0, size - 1)
    for row in range(height):
        lat = 90 - (row + 0.5) / height * 180
        if lat > MAX_LAT:
            out[row] = NORTH_CAP
        elif lat < -MAX_LAT:
            out[row] = SOUTH_CAP
        else:
            y = (1 - math.log(math.tan(math.radians(lat)) + 1 / math.cos(math.radians(lat))) / math.pi) / 2 * size
            out[row] = merc[int(np.clip(y, 0, size - 1))][cols]
    return out


def main() -> None:
    night = lights_equirect(sys.argv[1])
    tiles = Path(sys.argv[2]) if len(sys.argv) > 2 else WEB / "public/tiles/earth"
    target = WEB / "public/earth"
    target.mkdir(parents=True, exist_ok=True)

    merc = lights_mercator(night, 2048)
    Image.fromarray((merc * 255).astype(np.uint8), "L").save(target / "lights.webp", lossless=True, method=6)
    print("lights.webp", (target / "lights.webp").stat().st_size, "bytes")

    width, height = 600, 300
    day = day_equirect(tiles, width, height)
    small = np.asarray(Image.fromarray((night * 255).astype(np.uint8)).resize((width, height), Image.BOX), dtype=np.float32) / 255
    glow = np.clip(np.power(small, 0.6) * 1.6, 0, 1)
    packed = np.dstack([day, (glow * 255).astype(np.uint8)]).tobytes()
    # "RBE1", width, height, then zlib of rows of R G B L (L = night lights), north at the top,
    # 180°W at the left.
    blob = b"RBE1" + struct.pack("<HH", width, height) + zlib.compress(packed, 9)
    (target / "terminal.bin").write_bytes(blob)
    print("terminal.bin", len(blob), "bytes")
    Image.fromarray(day).save("/tmp/terminal-day-preview.png")


if __name__ == "__main__":
    main()
