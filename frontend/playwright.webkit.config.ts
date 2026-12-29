import { defineConfig } from '@playwright/test'

// WebKit gate: runs the full party-rehearsal golden path, the axe accessibility gate, the
// touch-target gate, the dialog keyboard/focus contract, and the payment flag-off regression
// (payment-display) in Safari's engine (iPhone-ish viewport) so Safari-only lifecycle and
// a11y regressions are caught in CI.
// Same seeded servers as e2e (scripts/e2e-backend.sh + Vite on :4173).
// retries: 0 locally and in CI so WebKit-only failures are never hidden.
export default defineConfig({
  testDir: './e2e',
  testMatch: /(golden-path|accessibility|touch-targets|dialog-a11y|payment-display|admin-date-inputs)\.spec\.ts$/,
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
