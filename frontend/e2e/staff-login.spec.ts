import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('staff sign-in links back to Opentap', async ({ page }) => {
  await page.goto('/staff')

  const backLink = page.getByRole('link', { name: 'Back to Opentap' })
  await expect(backLink).toBeVisible()
  await expect(backLink).toHaveAttribute('href', '/')
  const box = await backLink.boundingBox()
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(44)
  await screenshot(page, 'staff-login-back-home.png')

  await backLink.click()
  await expect(page).toHaveURL(/\/$/)
  await expect(page.getByRole('heading', { name: 'Opentap' })).toBeVisible()
  await expect(page.getByRole('navigation', { name: 'Get started' })).toBeVisible()
})

test('staff sign-in links to host login', async ({ page }) => {
  await page.goto('/staff')

  const backLink = page.getByRole('link', { name: 'Back to Opentap' })
  await expect(backLink).toBeVisible()
  await expect(backLink).toHaveAttribute('href', '/')

  const hostLink = page.getByRole('link', { name: 'Host log in' })
  await expect(hostLink).toBeVisible()
  await expect(hostLink).toHaveAttribute('href', '/login')
  const box = await hostLink.boundingBox()
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(44)
  await screenshot(page, 'staff-login-host-login.png')

  await hostLink.click()
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()
  await expect(page.getByLabel('Email')).toBeVisible()
  await expect(page.getByLabel('Password')).toBeVisible()
})

test('staff signs in with a valid shift code and redirects to the queue', async ({ page }) => {
  await page.goto('/staff')

  await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()
  const input = page.getByLabel('Shift code')
  await expect(input).toBeVisible()
  await input.fill('demo-2345-6789')
  await screenshot(page, 'staff-login.png')

  await page.getByRole('button', { name: 'Start shift' }).click()
  await page.waitForURL('**/staff/queue')
  await screenshot(page, 'staff-login-success.png')

  const me = await page.request.get('/api/staff/me')
  expect(me.status()).toBe(200)
  const body = await me.json()
  expect(body.bar.name).toBe('The Home Bar')
  expect(body.role).toBe('bartender')
})

test('staff sees an error for an invalid shift code', async ({ page }) => {
  await page.goto('/staff')

  await page.getByLabel('Shift code').fill('WRONG-CODE')
  await page.getByRole('button', { name: 'Start shift' }).click()

  await expect(page.getByRole('alert')).toHaveText('Invalid or expired code')
  expect(page.url()).toContain('/staff')
  expect(page.url()).not.toContain('/staff/queue')
  await expect(page.getByLabel('Shift code')).toHaveValue('WRONG-CODE')
  await screenshot(page, 'staff-login-error.png')
})

test('staff sees an error for a revoked shift code', async ({ page }) => {
  await page.goto('/staff')

  await page.getByLabel('Shift code').fill('revoked-2345')
  await page.getByRole('button', { name: 'Start shift' }).click()

  await expect(page.getByRole('alert')).toHaveText('Invalid or expired code')
  expect(page.url()).not.toContain('/staff/queue')
  await screenshot(page, 'staff-login-revoked.png')
})

test('staff sign-in surfaces rate-limit and server error details', async ({ page }) => {
  let status = 429
  let detail = 'Too many requests'
  await page.route('**/api/staff/session', async (route) => {
    await route.fulfill({
      status,
      contentType: 'application/json',
      headers: status === 429 ? { 'Retry-After': '60' } : {},
      body: JSON.stringify({ detail }),
    })
  })
  await page.goto('/staff')

  const input = page.getByLabel('Shift code')
  await input.fill('ABCD-1234')
  await page.getByRole('button', { name: 'Start shift' }).click()

  await expect(page.getByRole('alert')).toHaveText('Too many requests')
  await expect(input).toHaveValue('ABCD-1234')
  await expect(page.getByRole('button', { name: 'Start shift' })).toBeEnabled()
  await screenshot(page, 'staff-login-rate-limited.png')

  status = 500
  detail = 'SESSION_SECRET is not configured'
  await page.getByRole('button', { name: 'Start shift' }).click()

  await expect(page.getByRole('alert')).toHaveText('SESSION_SECRET is not configured')
  await screenshot(page, 'staff-login-server-error.png')
})
