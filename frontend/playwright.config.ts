import { defineConfig } from '@playwright/test'

// E2E / user-validation tests run against the seeded demo bar (scripts/seed_demo.py):
//   API:  http://127.0.0.1:8100  (uvicorn + local SQLite, started by e2e-backend.sh)
//   SPA:  http://127.0.0.1:4173  (Vite dev server; proxies /api -> 127.0.0.1:8100)
// Set SHOT_DIR to have tests save screenshots (used by the agent build workflow).
export default defineConfig({
  testDir: './e2e',
  fullyParallel: true,
  workers: process.env.CI ? 4 : undefined,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [['list'], ['html', { open: 'never' }]] : 'list',
  use: {
    baseURL: 'http://127.0.0.1:4173',
    trace: 'retain-on-failure',
  },
  projects: [
    {
      name: 'mobile-chromium',
      use: { browserName: 'chromium', viewport: { width: 390, height: 844 } },
    },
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
