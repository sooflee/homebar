import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('admin dashboard retries a transient session load failure in place', async ({ page }) => {
  let meRequests = 0
  let failMe = true
  await page.route('**/api/auth/me', async (route) => {
    meRequests += 1
    if (failMe) {
      await route.fulfill({ status: 503, contentType: 'application/json', body: '{}' })
      return
    }
    await route.continue()
  })

  await page.goto('/login')
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByLabel('Password').fill('demo-password')
  await page.getByRole('button', { name: 'Log in' }).click()

  await expect(page).toHaveURL(/\/admin$/)
  await expect(page.getByRole('heading', { name: 'Could not load admin' })).toBeVisible()
  await expect(
    page.getByText("We couldn't check your session. Please try again."),
  ).toBeVisible()
  await expect(page.getByRole('link', { name: 'Back to log in' })).toHaveAttribute(
    'href',
    '/login',
  )
  const retry = page.getByRole('button', { name: 'Retry' })
  await expect(retry).toBeVisible()
  const requestsBeforeRetry = meRequests
  expect(requestsBeforeRetry).toBeGreaterThanOrEqual(1)
  await screenshot(page, 'admin-load-error.png')

  failMe = false
  await retry.click()

  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Admin sections' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'View guest menu' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Retry' })).toHaveCount(0)
  expect(meRequests).toBeGreaterThan(requestsBeforeRetry)
  await screenshot(page, 'admin-load-retry-success.png')
})
