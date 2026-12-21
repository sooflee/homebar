import { defineConfig } from '@playwright/test'

// Read-only production persona audit: runs scripted journeys against the live deployment
// (no local servers) and records transcripts, screenshots and axe summaries for the LLM
// production critic. Override target with LIVE_BASE_URL (default the production Pages URL).
export default defineConfig({
  testDir: './production',
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: 'list',
  timeout: 60_000,
  use: {
    baseURL: process.env.LIVE_BASE_URL || 'https://homebar-8d5.pages.dev',
  },
  projects: [
    { name: 'chromium', use: { browserName: 'chromium' } },
    { name: 'webkit', use: { browserName: 'webkit' } },
  ],
})
