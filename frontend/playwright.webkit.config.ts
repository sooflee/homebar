import { defineConfig } from '@playwright/test'

// WebKit golden path: runs only the full party-rehearsal e2e test in Safari's engine
// (iPhone-ish viewport) so Safari-only lifecycle regressions are caught in CI.
// Same seeded servers as e2e (scripts/e2e-backend.sh + Vite on :4173).
// retries: 0 locally and in CI so WebKit-only failures are never hidden.
export default defineConfig({
  testDir: './e2e',
  testMatch: /golden-path\.spec\.ts$/,
  timeout: 60_000,
  retries: 0,
  forbidOnly: !!process.env.CI,
  reporter: 'list',
  use: {
    baseURL: 'http://127.0.0.1:4173',
    trace: 'retain-on-failure',
  },
  projects: [
    {
      name: 'mobile-webkit',
      use: { browserName: 'webkit', viewport: { width: 390, height: 844 } },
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
