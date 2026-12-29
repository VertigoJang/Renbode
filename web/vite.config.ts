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
        background_color: "#070d1a",
        theme_color: "#070d1a",
        icons: [
          { src: "icons/icon-192.png", sizes: "192x192", type: "image/png" },
          { src: "icons/icon-512.png", sizes: "512x512", type: "image/png" },
          { src: "icons/icon-512.png", sizes: "512x512", type: "image/png", purpose: "maskable" },
        ],
      },
      workbox: {
        globPatterns: ["**/*.{js,mjs,css,html,svg,png}"],
        navigateFallbackDenylist: [/\/data\//],
        // Data must always be fresh; the cache is only a fallback when the device is offline.
        runtimeCaching: [
          { urlPattern: /\/data\/.*\.json/, handler: "NetworkFirst", options: { cacheName: "data", networkTimeoutSeconds: 8 } },
        ],
      },
    }),
  ],
});
