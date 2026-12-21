import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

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
