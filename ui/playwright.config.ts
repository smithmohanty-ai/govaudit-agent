import { defineConfig } from "@playwright/test";

const onCi = Boolean(process.env.CI);

// Serves the built web view with no API, so the page falls back to the recorded run.
export default defineConfig({
  testDir: "e2e",
  use: {
    baseURL: "http://127.0.0.1:4173",
    channel: onCi ? undefined : "chrome",
    viewport: { width: 1440, height: 860 },
    deviceScaleFactor: process.env.SHOTS ? 2 : 1,
  },
  webServer: {
    command: "pnpm preview --host 127.0.0.1 --port 4173 --strictPort",
    url: "http://127.0.0.1:4173",
    reuseExistingServer: !onCi,
  },
});
