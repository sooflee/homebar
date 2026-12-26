import { expect, test, type Page } from '@playwright/test'

import { screenshot } from './helpers'

async function signInAsDemoAdmin(page: Page): Promise<void> {
  await page.goto('/login')
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByLabel('Password').fill('demo-password')
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/admin$/)
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
}

test('host follows the quick-start links to shift codes and the guest menu', async ({
  page,
}) => {
  await page.goto('/admin')
  await expect(page).toHaveURL(/\/login$/)

  await signInAsDemoAdmin(page)

  const quickStart = page.getByRole('region', { name: 'Host quick-start' })
  await expect(quickStart).toBeVisible()
  await expect(
    quickStart.getByText('Three things to do before guests arrive:'),
  ).toBeVisible()
  await expect(quickStart.getByText('Share the guest menu')).toBeVisible()
  await expect(
    quickStart.getByText('Copy the guest link or let guests scan the QR code.'),
  ).toBeVisible()
  await expect(quickStart.getByRole('link', { name: 'Guest link and QR' })).toHaveAttribute(
    'href',
    '#guest-menu-share',
  )
  await expect(
    quickStart.locator('strong').filter({ hasText: 'Create a shift code' }),
  ).toBeVisible()
  await expect(
    quickStart.getByText(
      'Give staff a shift code so they can sign in to the queue and menu.',
    ),
  ).toBeVisible()
  await expect(quickStart.getByText('Open the guest menu')).toBeVisible()
  await expect(
    quickStart.getByText('Preview exactly what guests see on their phones.'),
  ).toBeVisible()
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 })
    const fits = await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    )
    expect(fits, `quick-start card overflows at ${width}px`).toBe(true)
  }
  await page.setViewportSize({ width: 390, height: 844 })
  await screenshot(page, 'admin-quick-start-mobile.png')

  await quickStart.getByRole('link', { name: 'Create a shift code' }).click()
  await expect(page).toHaveURL(/\/admin\/shift-codes$/)
  await expect(page.getByRole('heading', { name: 'Shift codes' })).toBeVisible()
  await screenshot(page, 'admin-quick-start-shift-codes.png')

  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await page
    .getByRole('region', { name: 'Host quick-start' })
    .getByRole('link', { name: 'Open guest menu' })
    .click()
  await expect(page).toHaveURL(/\/b\/demo-bar$/)
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await screenshot(page, 'admin-quick-start-guest-menu.png')
})

test('quick-start card fits the desktop admin layout without overflow', async ({ page }) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  await signInAsDemoAdmin(page)

  const quickStart = page.getByRole('region', { name: 'Host quick-start' })
  const guestShare = page.getByRole('region', { name: 'Guest menu link' })
  await expect(quickStart).toBeVisible()
  await expect(guestShare).toBeVisible()

  const quickStartBox = await quickStart.boundingBox()
  const guestShareBox = await guestShare.boundingBox()
  expect(quickStartBox).not.toBeNull()
  expect(guestShareBox).not.toBeNull()
  expect(quickStartBox!.x + quickStartBox!.width).toBeLessThanOrEqual(guestShareBox!.x + 1)

  const fitsViewport = await page.evaluate(
    () => document.documentElement.scrollWidth <= window.innerWidth,
  )
  expect(fitsViewport).toBe(true)
  await screenshot(page, 'admin-quick-start-desktop.png')
})
