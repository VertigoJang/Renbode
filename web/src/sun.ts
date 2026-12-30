// SPDX-License-Identifier: AGPL-3.0-only
// Where the sun stands over the Earth right now, and the night picture drawn from it.

const RAD = Math.PI / 180;

/** The point on Earth where the sun is straight overhead. Good to a fraction of a degree. */
export function subsolarPoint(date: Date): { lat: number; lon: number } {
  const d = (date.getTime() - Date.UTC(2000, 0, 1, 12)) / 86_400_000; // days since J2000
  const g = (357.529 + 0.98560028 * d) * RAD;
  const q = 280.459 + 0.98564736 * d;
  const L = (q + 1.915 * Math.sin(g) + 0.02 * Math.sin(2 * g)) * RAD;
  const e = (23.439 - 0.00000036 * d) * RAD;
  const declination = Math.asin(Math.sin(e) * Math.sin(L));
  const rightAscension = Math.atan2(Math.cos(e) * Math.sin(L), Math.cos(L));
  const gmstHours = (((18.697374558 + 24.06570982441908 * d) % 24) + 24) % 24;
  let lon = rightAscension / RAD - gmstHours * 15;
  lon = ((((lon + 180) % 360) + 360) % 360) - 180;
  return { lat: declination / RAD, lon };
}

export const MERCATOR_MAX_LAT = 85.051129;

// Sun height where the veil starts (just above the horizon) and where night is complete
// (astronomical twilight, 18° below). The values are sines of those angles.
const START = 0.052;
const SPAN = 0.052 + 0.309;
export const VEIL = 0.8;
export const VEIL_RGB: [number, number, number] = [3, 7, 18];

/** 0 in daylight, 1 in full night, smooth through twilight. `height` is the sine of the sun's altitude. */
function darkness(height: number): number {
  if (height >= START) return 0;
  const n = Math.min(1, (START - height) / SPAN);
  return n * n * (3 - 2 * n);
}

/** How dark it is at one place right now (0 day … 1 night). */
export function darknessAt(lat: number, lon: number, date: Date): number {
  const sun = subsolarPoint(date);
  return darkness(
    Math.sin(sun.lat * RAD) * Math.sin(lat * RAD) + Math.cos(sun.lat * RAD) * Math.cos(lat * RAD) * Math.cos((lon - sun.lon) * RAD),
  );
}

/**
 * Paints the night side into a square Web-Mercator canvas. Without `lights` it paints the dark
 * veil that fades in through twilight; with `lights` (one brightness byte per pixel) it paints
 * only the city lights, which come on as the sky darkens.
 */
export function paintNight(canvas: HTMLCanvasElement, lights: Uint8Array | null, date: Date): void {
  const size = canvas.width;
  const ctx = canvas.getContext("2d");
  if (!ctx) return;
  const sun = subsolarPoint(date);
  const sinDec = Math.sin(sun.lat * RAD);
  const cosDec = Math.cos(sun.lat * RAD);
  const rowA = new Float32Array(size); // sin(dec)·sin(lat)
  const rowB = new Float32Array(size); // cos(dec)·cos(lat)
  for (let y = 0; y < size; y += 1) {
    const lat = Math.atan(Math.sinh(Math.PI * (1 - (2 * (y + 0.5)) / size)));
    rowA[y] = sinDec * Math.sin(lat);
    rowB[y] = cosDec * Math.cos(lat);
  }
  const col = new Float32Array(size); // cos(hour angle)
  for (let x = 0; x < size; x += 1) {
    const lon = ((x + 0.5) / size) * 360 - 180;
    col[x] = Math.cos((lon - sun.lon) * RAD);
  }
  const image = ctx.createImageData(size, size);
  const px = image.data;
  for (let y = 0; y < size; y += 1) {
    const a = rowA[y];
    const b = rowB[y];
    let i = y * size * 4;
    let k = y * size;
    for (let x = 0; x < size; x += 1, i += 4, k += 1) {
      const height = a + b * col[x];
      if (height >= START) continue;
      const n = darkness(height);
      if (lights) {
        const level = lights[k];
        if (level === 0 || n <= 0.35) continue;
        px[i] = 255;
        px[i + 1] = 208;
        px[i + 2] = 138;
        px[i + 3] = level * ((n - 0.35) / 0.65);
      } else {
        px[i] = VEIL_RGB[0];
        px[i + 1] = VEIL_RGB[1];
        px[i + 2] = VEIL_RGB[2];
        px[i + 3] = VEIL * n * 255;
      }
    }
  }
  ctx.putImageData(image, 0, 0);
}

/** Reads the lights picture into one brightness byte per pixel, scaled to `size`. */
export async function loadLights(url: string, size: number): Promise<Uint8Array> {
  const img = new Image();
  img.decoding = "async";
  img.src = url;
  await img.decode();
  const canvas = document.createElement("canvas");
  canvas.width = size;
  canvas.height = size;
  const ctx = canvas.getContext("2d", { willReadFrequently: true });
  if (!ctx) throw new Error("no 2d canvas");
  ctx.drawImage(img, 0, 0, size, size);
  const rgba = ctx.getImageData(0, 0, size, size).data;
  const raw = new Float32Array(size * size);
  for (let i = 0, k = 0; k < raw.length; i += 4, k += 1) raw[k] = rgba[i] / 255;
  // The picture has one value per 20 km. A light spread to its neighbours reads as a glow
  // instead of a grid of squares when the globe is zoomed in.
  const out = new Uint8Array(size * size);
  for (let y = 0; y < size; y += 1) {
    const up = y > 0 ? -size : 0;
    const down = y < size - 1 ? size : 0;
    for (let x = 0; x < size; x += 1) {
      const k = y * size + x;
      const left = x > 0 ? -1 : size - 1; // the map wraps around east to west
      const right = x < size - 1 ? 1 : 1 - size;
      const soft =
        raw[k] * 0.36 +
        (raw[k + left] + raw[k + right] + raw[k + up] + raw[k + down]) * 0.11 +
        (raw[k + up + left] + raw[k + up + right] + raw[k + down + left] + raw[k + down + right]) * 0.05;
      // A gentle curve keeps small towns visible without blowing out the big cities.
      out[k] = Math.min(255, Math.round(255 * Math.pow(soft, 0.72) * 1.2));
    }
  }
  canvas.width = 0;
  canvas.height = 0;
  return out;
}
