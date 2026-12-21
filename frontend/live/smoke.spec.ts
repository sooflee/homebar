import { expect, test } from '@playwright/test'

import { screenshot } from '../e2e/helpers'

// Read-only production smoke: hits the live Pages origin (SPA + Pages Functions /api proxy
// -> Cloudflare Worker -> D1). Never creates orders or mutates data.

test('API health + database are reachable through the Pages proxy', async ({ request }) => {
  const response = await request.get('/api/health')
  expect(response.status()).toBe(200)
  const body = (await response.json()) as {
    status: string
    database: boolean
    release?: string
  }
  expect(body.status).toBe('ok')
  expect(body.database).toBe(true)
  expect(typeof body.release).toBe('string')
  expect((body.release ?? '').length).toBeGreaterThan(0)
})

test('deployed release matches main HEAD (no stale deploy)', async ({ request }) => {
  const expected = process.env.EXPECTED_RELEASE?.trim()
  test.skip(!expected, 'EXPECTED_RELEASE not set (set it to the main short SHA)')
  const healthResponse = await request.get('/api/health')
  expect(healthResponse.status()).toBe(200)
  const health = (await healthResponse.json()) as { release?: string }
  expect(health.release, 'Worker/API release differs from main HEAD').toBe(expected)
  const htmlResponse = await request.get('/')
  expect(htmlResponse.status()).toBe(200)
  const html = await htmlResponse.text()
  const match = /<meta name="homebar-release" content="([^"]+)"/.exec(html)
  expect(match?.[1], 'Pages SPA build release meta is missing or differs from main HEAD').toBe(
    expected,
  )
})

test('landing page renders and reaches the API', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Homebar' })).toBeVisible()
  await expect(page.getByText('API and database are reachable.')).toBeVisible()
  await expect(page.getByLabel('Bar code')).toBeVisible()
  await screenshot(page, 'live-landing.png')
})

test('seeded demo bar menu loads from production D1', async ({ page }) => {
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Classics' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Beer & Wine' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add Negroni' })).toBeVisible()
  await expect(page.getByText('Sold out')).toBeVisible()
  await expect(page.getByText('Free', { exact: true })).toBeVisible()
  await screenshot(page, 'live-guest-menu.png')
})

test('unknown bar slug shows the not-found state, not a crash', async ({ page }) => {
  await page.goto('/b/does-not-exist')
  await expect(page.getByRole('heading', { name: 'Bar not found' })).toBeVisible()
})

test('unknown route falls back to the SPA 404 page', async ({ page }) => {
  await page.goto('/definitely-not-a-page')
  await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible()
})

test('staff login page renders', async ({ page }) => {
  await page.goto('/staff')
  await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()
  await expect(page.getByLabel('Shift code')).toBeVisible()
})
