import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('render error shows recovery screen and reports error', async ({ page }) => {
  await page.route('**/api/bars/demo-bar', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ bar: null, categories: 'broken', drinks: [] }),
    })
  })

  const [response] = await Promise.all([
    page.waitForResponse(
      (res) =>
        res.url().endsWith('/api/bars/client-errors') && res.request().method() === 'POST',
    ),
    page.goto('/b/demo-bar'),
  ])

  await expect(page.getByRole('alert')).toBeVisible()
  await expect(page).toHaveTitle('Something went wrong — Homebar')
  await expect(
    page.getByRole('heading', { level: 1, name: 'Something went wrong' }),
  ).toBeVisible()
  await expect(page.getByRole('button', { name: 'Reload page' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Back to menu' })).toBeVisible()
  await screenshot(page, 'error-boundary.png')

  expect(response.status()).toBe(202)
  const body = response.request().postDataJSON() as Record<string, unknown>
  expect(body.route).toBe('/b/demo-bar')
  expect(body.bar_slug).toBe('demo-bar')
  expect(typeof body.error_name).toBe('string')
  expect(String(body.error_name).length).toBeGreaterThan(0)
  expect(typeof body.release).toBe('string')
  expect(String(body.release).length).toBeGreaterThan(0)
  expect(typeof body.error_message).toBe('string')
  expect(String(body.error_message).length).toBeGreaterThan(0)
  expect('guest_token' in body).toBe(false)

  await page.getByRole('link', { name: 'Back to menu' }).click()
  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByRole('heading', { name: 'Homebar' })).toBeVisible()
  await screenshot(page, 'error-boundary-recovered.png')
})

test('unhandled rejection is reported without crashing the page', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Homebar' })).toBeVisible()

  const [response] = await Promise.all([
    page.waitForResponse(
      (res) =>
        res.url().endsWith('/api/bars/client-errors') && res.request().method() === 'POST',
    ),
    page.evaluate(() => {
      void Promise.reject(new Error('e2e unhandled'))
    }),
  ])

  expect(response.status()).toBe(202)
  const body = response.request().postDataJSON() as Record<string, unknown>
  expect(body.route).toBe('/')
  expect(body.error_name).toBe('Error')
  expect(body.error_message).toBe('e2e unhandled')
  expect('bar_slug' in body).toBe(false)
  expect('guest_token' in body).toBe(false)

  await expect(page.getByRole('heading', { name: 'Homebar' })).toBeVisible()
  await screenshot(page, 'error-boundary-unhandled.png')
})
