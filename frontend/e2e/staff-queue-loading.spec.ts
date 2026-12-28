import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('signed-out queue shows an auth-neutral checking state with a sign-in link', async ({
  page,
}) => {
  let releaseMe!: (status: number) => void
  const meGate = new Promise<number>((resolve) => {
    releaseMe = resolve
  })
  let meRequests = 0
  await page.route('**/api/staff/me', async (route) => {
    meRequests += 1
    const status = await meGate
    await route
      .fulfill({
        status,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'Not authenticated' }),
      })
      .catch(() => {})
  })

  await page.goto('/staff/queue')
  await expect.poll(() => meRequests).toBeGreaterThanOrEqual(1)

  await expect(
    page.getByRole('heading', { level: 1, name: 'Checking sign-in…' }),
  ).toBeVisible()
  await expect(page).toHaveTitle('Checking sign-in — Opentap')
  await expect(page.getByText('Loading queue…')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Order queue' })).toHaveCount(0)
  const link = page.getByRole('link', { name: 'Staff sign in' })
  await expect(link).toBeVisible()
  await expect(link).toHaveAttribute('href', '/staff')
  const box = await link.boundingBox()
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(44)

  const results = await new AxeBuilder({ page }).analyze()
  const headingViolations = results.violations.filter(
    (violation) => violation.id === 'page-has-heading-one',
  )
  expect(headingViolations).toEqual([])
  await screenshot(page, 'staff-queue-checking-signin.png')

  releaseMe(401)
  await expect(
    page.getByRole('heading', { level: 1, name: 'Staff sign in required' }),
  ).toBeVisible()
  await expect(page.getByRole('link', { name: 'Staff sign in' })).toHaveAttribute(
    'href',
    '/staff',
  )
  await expect(page.getByText('Loading queue…')).toHaveCount(0)
  await screenshot(page, 'staff-queue-signed-out-after-loading.png')
})

test('stalled sign-in check falls back to the retry error state', async ({ page }) => {
  await page.clock.install()
  let releaseMe!: () => void
  const meGate = new Promise<void>((resolve) => {
    releaseMe = resolve
  })
  let meRequests = 0
  await page.route('**/api/staff/me', async (route) => {
    meRequests += 1
    await meGate
    await route.abort().catch(() => {})
  })

  await page.goto('/staff/queue')
  await expect.poll(() => meRequests).toBeGreaterThanOrEqual(1)
  await expect(
    page.getByRole('heading', { level: 1, name: 'Checking sign-in…' }),
  ).toBeVisible()

  await page.clock.fastForward(10_000)

  await expect(page.getByRole('heading', { level: 1, name: 'Order queue' })).toBeVisible()
  await expect(page).toHaveTitle('Order queue — Opentap')
  await expect(page.getByRole('alert')).toHaveText('Could not load queue')
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible()
  await expect(page.getByText('Loading queue…')).toHaveCount(0)
  await expect(
    page.getByRole('heading', { level: 1, name: 'Checking sign-in…' }),
  ).toHaveCount(0)
  await screenshot(page, 'staff-queue-checking-timeout.png')

  releaseMe()
})
