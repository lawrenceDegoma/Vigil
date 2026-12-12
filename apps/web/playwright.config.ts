import { defineConfig } from "@playwright/test";

// End-to-end checks against the LOCAL Supabase stack with fake data (npm run e2e).
// Needs: local stack running, `npm run dev:functions` for clip links.
export default defineConfig({
  testDir: "e2e",
  globalSetup: "./e2e/global-setup.ts",
  workers: 1,
  timeout: 30_000,
  use: {
    baseURL: "http://localhost:5173/",
    channel: process.env.PW_CHANNEL ?? "chrome",
    viewport: { width: 390, height: 844 },
    colorScheme: "dark",
  },
  webServer: {
    command: "npx vite",
    url: "http://localhost:5173/",
    reuseExistingServer: true,
  },
});
