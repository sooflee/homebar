import { defineConfig } from '@playwright/test'

// Live smoke tests: read-only checks against the deployed Cloudflare Pages URL (no local
// servers). Override target with LIVE_BASE_URL (default https://homebar-8d5.pages.dev).
export default defineConfig({
  testDir: './live',
  fullyParallel: true,
  retries: 1,
  reporter: [['list']],
  timeout: 30_000,
  use: {
    baseURL: process.env.LIVE_BASE_URL || 'https://homebar-8d5.pages.dev',
    trace: 'retain-on-failure',
  },
  projects: [{ name: 'chromium', use: { browserName: 'chromium' } }],
})
