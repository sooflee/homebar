import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('host follows the Host quick start card to the guest link, shift codes, and guest menu', async ({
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

  const runbook = page.getByRole('region', { name: 'Host quick start' })
  await expect(runbook).toBeVisible()
  await expect(runbook.getByRole('heading', { name: 'Host quick start' })).toBeVisible()

  const stepList = runbook.locator('ol.admin-runbook-steps')
  expect(await stepList.evaluate((element) => element.tagName)).toBe('OL')
  const steps = runbook.getByRole('listitem')
  await expect(steps).toHaveCount(3)
  await expect(steps.nth(0)).toContainText('Share the guest menu.')
  await expect(steps.nth(1)).toContainText('Create a shift code for staff.')
  await expect(steps.nth(2)).toContainText('Preview the guest menu.')

  const guestLink = runbook.getByRole('link', { name: 'Show the guest link and QR code' })
  const shiftCodeLink = runbook.getByRole('link', { name: 'Create a shift code' })
  const guestMenuLink = runbook.getByRole('link', { name: 'Open the guest menu' })
  await expect(guestLink).toBeVisible()
  await expect(shiftCodeLink).toBeVisible()
  await expect(guestMenuLink).toBeVisible()
  await expect(guestLink).toHaveAttribute('href', '#guest-menu-link')
  await expect(shiftCodeLink).toHaveAttribute('href', '/admin/shift-codes')
  await expect(guestMenuLink).toHaveAttribute('href', '/b/demo-bar')

  for (const link of [guestLink, shiftCodeLink, guestMenuLink]) {
    const box = await link.boundingBox()
    expect(box, 'runbook link has no bounding box').not.toBeNull()
    expect(box!.width, 'runbook link width is below 44px').toBeGreaterThanOrEqual(44)
    expect(box!.height, 'runbook link height is below 44px').toBeGreaterThanOrEqual(44)
  }

  const fitsViewport = await page.evaluate(
    () => document.documentElement.scrollWidth <= window.innerWidth,
  )
  expect(fitsViewport).toBe(true)
  await screenshot(page, 'admin-runbook-dashboard.png')

  await guestLink.click()
  await expect(page).toHaveURL(/\/admin#guest-menu-link$/)
  const guestShare = page.getByRole('region', { name: 'Guest menu link' })
  await expect(guestShare).toBeInViewport()
  await expect(guestShare.getByRole('heading', { name: 'Guest menu link' })).toBeVisible()
  await screenshot(page, 'admin-runbook-guest-link.png')

  await shiftCodeLink.click()
  await expect(page).toHaveURL(/\/admin\/shift-codes$/)
  await expect(page.getByRole('heading', { name: 'Shift codes' })).toBeVisible()
  await screenshot(page, 'admin-runbook-shift-codes.png')

  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Host quick start' })).toBeVisible()
  await page.getByRole('link', { name: 'Open the guest menu' }).click()
  await expect(page).toHaveURL(/\/b\/demo-bar$/)
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await screenshot(page, 'admin-runbook-guest-menu.png')
})
