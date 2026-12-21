import { defineConfig } from '@playwright/test'

// UX persona simulation: runs scripted "acting as a user" journeys against the seeded demo
// app and writes transcripts + screenshots + axe summaries to UX_ARTIFACT_DIR for the LLM UX
// critic. Runs on Chromium and WebKit (iPhone-ish Safari engine) — same seeded servers as
// e2e (scripts/e2e-backend.sh + Vite on :4173).
export default defineConfig({
  testDir: './personas',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: 'list',
  timeout: 60_000,
  use: {
    baseURL: 'http://127.0.0.1:4173',
  },
  projects: [
    { name: 'chromium', use: { browserName: 'chromium' } },
    { name: 'webkit', use: { browserName: 'webkit' } },
  ],
  webServer: [
    {
      command: 'bash ../scripts/e2e-backend.sh',
      url: 'http://127.0.0.1:8100/api/health',
      reuseExistingServer: !process.env.CI,
      timeout: 60_000,
    },
    {
      command: 'npm run dev -- --host 127.0.0.1 --port 4173',
      url: 'http://127.0.0.1:4173',
      reuseExistingServer: !process.env.CI,
      timeout: 60_000,
    },
  ],
})
