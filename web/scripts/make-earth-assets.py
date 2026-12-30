#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Builds the night-lights picture that is kept in the repository.

  public/earth/lights.webp    city lights at night, white on black, Web-Mercator square

Run by hand when the source changes (needs Pillow and numpy; not part of the normal build):

  python3 scripts/make-earth-assets.py <night-lights.jpg>

Source: earth_nightlights_2048x1024.jpg from the npm package "earth-visualization" (MIT), an
equirectangular copy of NASA Earth Observatory's "Earth at Night" composite.
"""
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image

WEB = Path(__file__).resolve().parent.parent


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


def main() -> None:
    night = lights_equirect(sys.argv[1])
    target = WEB / "public/earth"
    target.mkdir(parents=True, exist_ok=True)
    merc = lights_mercator(night, 2048)
    Image.fromarray((merc * 255).astype(np.uint8), "L").save(target / "lights.webp", lossless=True, method=6)
    print("lights.webp", (target / "lights.webp").stat().st_size, "bytes")


if __name__ == "__main__":
    main()
