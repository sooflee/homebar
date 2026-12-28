import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('host uses the admin quick start card to reach shift codes and the guest menu', async ({
  page,
}) => {
  await page.goto('/admin')
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByLabel('Password').fill('demo-password')
  await page.getByRole('button', { name: 'Log in' }).click()

  await expect(page).toHaveURL(/\/admin$/)
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()

  const quickStart = page.getByRole('region', { name: 'Host quick start' })
  await expect(quickStart).toBeVisible()
  await expect(
    quickStart.getByRole('heading', { name: 'Host quick start' }),
  ).toBeVisible()
  const steps = quickStart.getByRole('list').getByRole('listitem')
  await expect(steps).toHaveCount(3)

  const shareLink = quickStart.getByRole('link', { name: 'Share guest link and QR code' })
  const shiftCodeLink = quickStart.getByRole('link', { name: 'Create a shift code' })
  const guestMenuLink = quickStart.getByRole('link', { name: 'Open the guest menu' })
  await expect(shareLink).toHaveAttribute('href', '#guest-menu-link')
  await expect(shiftCodeLink).toHaveAttribute('href', '/admin/shift-codes')
  await expect(guestMenuLink).toHaveAttribute('href', '/b/demo-bar')

  const fitsViewport = await page.evaluate(
    () => document.documentElement.scrollWidth <= window.innerWidth,
  )
  expect(fitsViewport).toBe(true)
  await screenshot(page, 'admin-quick-start.png')

  await shareLink.click()
  await expect(page).toHaveURL(/#guest-menu-link$/)
  await expect(page.getByRole('heading', { name: 'Guest menu link' })).toBeVisible()
  await expect(page.getByRole('img', { name: /^QR code for / })).toBeVisible()

  await shiftCodeLink.click()
  await expect(page).toHaveURL(/\/admin\/shift-codes$/)
  await expect(page.getByRole('heading', { name: 'Shift codes' })).toBeVisible()
  await screenshot(page, 'admin-quick-start-shift-codes.png')

  await page.goto('/admin')
  await expect(page.getByRole('region', { name: 'Host quick start' })).toBeVisible()
  await page.getByRole('link', { name: 'Open the guest menu' }).click()
  await expect(page).toHaveURL(/\/b\/demo-bar$/)
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await screenshot(page, 'admin-quick-start-guest-menu.png')
})
