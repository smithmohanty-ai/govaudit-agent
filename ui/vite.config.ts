import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const API = "http://127.0.0.1:8770";
const DEV_ORIGINS = new Set(["http://localhost:5173", "http://127.0.0.1:5173"]);

export default defineConfig({
  plugins: [react(), tailwindcss()],
  base: "./",
  resolve: {
    alias: { "@": path.resolve(import.meta.dirname, "./src") },
  },
  server: {
    cors: false,
    proxy: {
      "/api": {
        target: API,
        changeOrigin: true,
        // The API accepts only its own origin. Rewrite the dev page's origin to it;
        // any other origin is passed through unchanged, so the API refuses it.
        configure: (proxy) =>
          proxy.on("proxyReq", (proxyReq, req) => {
            const origin = req.headers.origin;
            if (origin && DEV_ORIGINS.has(origin)) proxyReq.setHeader("origin", API);
          }),
      },
    },
  },
});
