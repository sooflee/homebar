// Read-only request guard for live smoke. Every /api/** browser request is classified by the
// same policy as the production persona audit: safe reads pass through, analytics/error
// beacons are stubbed locally with 204, and every other mutation is blocked with 403 and
// recorded as a violation (which fails the smoke test).

import type { Page } from '@playwright/test'

import { classifyRequest } from '../production/readOnly'

export type ReadOnlyGuard = {
  violations: string[]
}

export async function installReadOnlyGuard(page: Page): Promise<ReadOnlyGuard> {
  const violations: string[] = []
  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const method = request.method()
    const pathname = new URL(request.url()).pathname
    const decision = classifyRequest(method, pathname)
    if (decision === 'allow') {
      await route.continue()
      return
    }
    if (decision === 'stub') {
      await route.fulfill({ status: 204 })
      return
    }
    violations.push(`${method.toUpperCase()} ${pathname}`)
    await route.fulfill({
      status: 403,
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'read-only live smoke' }),
    })
  })
  return { violations }
}
