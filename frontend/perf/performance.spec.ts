import { expect, test, type Page } from '@playwright/test'

import { screenshot } from '../e2e/helpers'

const LCP_BUDGET_MS = 2500

async function measureLcp(page: Page, url: string, heading: string): Promise<number> {
  await page.addInitScript(() => {
    const w = window as unknown as { __lcp?: number }
    w.__lcp = 0
    new PerformanceObserver((list) => {
      for (const entry of list.getEntries()) {
        w.__lcp = entry.startTime
      }
    }).observe({ type: 'largest-contentful-paint', buffered: true })
  })
  await page.goto(url, { waitUntil: 'load' })
  await expect(page.getByRole('heading', { name: heading })).toBeVisible()
  await page.waitForTimeout(500)
  return page.evaluate(() => (window as unknown as { __lcp?: number }).__lcp ?? 0)
}

test('landing page LCP stays within budget', async ({ page }) => {
  const lcp = await measureLcp(page, '/', 'Homebar')
  await screenshot(page, 'perf-landing.png')
  expect(lcp, `landing LCP ${lcp}ms exceeds budget ${LCP_BUDGET_MS}ms`).toBeGreaterThan(0)
  expect(lcp, `landing LCP ${lcp}ms exceeds budget ${LCP_BUDGET_MS}ms`).toBeLessThanOrEqual(
    LCP_BUDGET_MS,
  )
})

test('guest menu LCP stays within budget', async ({ page }) => {
  const lcp = await measureLcp(page, '/b/demo-bar', 'The Home Bar')
  await screenshot(page, 'perf-guest-menu.png')
  expect(lcp, `guest menu LCP ${lcp}ms exceeds budget ${LCP_BUDGET_MS}ms`).toBeGreaterThan(0)
  expect(lcp, `guest menu LCP ${lcp}ms exceeds budget ${LCP_BUDGET_MS}ms`).toBeLessThanOrEqual(
    LCP_BUDGET_MS,
  )
})
