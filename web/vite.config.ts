// SPDX-License-Identifier: AGPL-3.0-only
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { VitePWA } from "vite-plugin-pwa";
import { execSync } from "node:child_process";

// The commit this page was built from, shown in the voice menu so that an old copy can be told apart.
const build = (() => {
  try {
    return execSync("git rev-parse --short HEAD", { stdio: ["ignore", "pipe", "ignore"] }).toString().trim() || "dev";
  } catch {
    return "dev";
  }
})();

// base "./" lets the same build run from a domain root, a sub-folder or GitHub Pages.
export default defineConfig({
  define: { __BUILD__: JSON.stringify(build) },
  base: "./",
  plugins: [
    react(),
    VitePWA({
      registerType: "autoUpdate",
      includeAssets: ["icons/icon.svg"],
      manifest: {
        name: "Renbode",
        short_name: "Renbode",
        description: "Free, open-source conflict news with multilingual briefings.",
        start_url: ".",
        display: "standalone",
        background_color: "#06090f",
        theme_color: "#06090f",
        icons: [
          { src: "icons/icon-192.png", sizes: "192x192", type: "image/png" },
          { src: "icons/icon-512.png", sizes: "512x512", type: "image/png" },
          // The same picture, smaller in the middle: a launcher may cut a circle out of this one.
          { src: "icons/icon-maskable-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
        ],
      },
      workbox: {
        globPatterns: ["**/*.{js,mjs,css,html,svg,png}"],
        // The app itself is one file of a little over 2 MB (the map library and the country shapes).
        // It must be kept for offline use, so the limit is above the default of 2 MiB.
        maximumFileSizeToCacheInBytes: 4 * 1024 * 1024,
        // Satellite tiles (about 120 MB) and font files are fetched when needed, never all at once.
        globIgnores: ["tiles/**", "earth/**"],
        navigateFallbackDenylist: [/\/data\//, /\/tiles\//],
        // Data must always be fresh; the cache is only a fallback when the device is offline.
        runtimeCaching: [
          { urlPattern: /\/data\/.*\.json/, handler: "NetworkFirst", options: { cacheName: "data", networkTimeoutSeconds: 8 } },
          // Parts of the globe already looked at stay available offline; the cache is capped.
          {
            urlPattern: /\/tiles\/earth\/.*\.jpeg$/, handler: "CacheFirst",
            options: { cacheName: "earth", expiration: { maxEntries: 1500, maxAgeSeconds: 90 * 24 * 3600 } },
          },
          { urlPattern: /\/(earth\/lights\.webp|tiles\/earth\.json)$/, handler: "StaleWhileRevalidate", options: { cacheName: "earth-meta" } },
          { urlPattern: /\.woff2$/, handler: "CacheFirst", options: { cacheName: "fonts", expiration: { maxEntries: 120 } } },
        ],
      },
    }),
  ],
});
