// SPDX-License-Identifier: AGPL-3.0-only
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";
import { VitePWA } from "vite-plugin-pwa";

// base "./" lets the same build run from a domain root, a sub-folder or GitHub Pages.
export default defineConfig({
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
        background_color: "#03050a",
        theme_color: "#03050a",
        icons: [
          { src: "icons/icon-192.png", sizes: "192x192", type: "image/png" },
          { src: "icons/icon-512.png", sizes: "512x512", type: "image/png" },
          { src: "icons/icon-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
        ],
      },
      workbox: {
        globPatterns: ["**/*.{js,mjs,css,html,svg,png}"],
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
