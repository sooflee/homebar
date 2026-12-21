import { expect, test } from '@playwright/test'

import { screenshot } from '../e2e/helpers'

// Read-only production smoke: hits the live Pages origin (SPA + Pages Functions /api proxy
// -> Cloudflare Worker -> D1). Never creates orders or mutates data.

test('API health + database are reachable through the Pages proxy', async ({ request }) => {
  const response = await request.get('/api/health')
  expect(response.status()).toBe(200)
  expect(await response.json()).toEqual({ status: 'ok', database: true })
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
