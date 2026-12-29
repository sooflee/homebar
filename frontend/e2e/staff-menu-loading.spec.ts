import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('staff menu manager shows loaded content after delayed menu requests', async ({ page }) => {
  await page.goto('/staff')
  await page.getByLabel('Shift code').fill('DEMO-2345-6789')
  await page.getByRole('button', { name: 'Start shift' }).click()
  await page.waitForURL('**/staff/queue')

  let releaseMenu!: () => void
  const menuGate = new Promise<void>((resolve) => {
    releaseMenu = resolve
  })
  let heldRequests = 0
  await page.route('**/api/staff/menu/**', async (route) => {
    heldRequests += 1
    await menuGate
    await route.continue()
  })

  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  await expect(page.getByText('Loading menu…')).toBeVisible()
  await expect.poll(() => heldRequests).toBeGreaterThanOrEqual(2)
  await screenshot(page, 'staff-menu-loading.png')

  releaseMenu()
  await expect(page.getByRole('heading', { name: 'Categories', level: 2 })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Menu items', level: 2 })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Classics', level: 3 })).toBeVisible()
  await expect(
    page.getByRole('navigation', { name: 'Staff navigation' }).getByRole('link', {
      name: 'Order queue',
    }),
  ).toBeVisible()
  await expect(
    page.getByRole('button', { name: /^Mark (sold out|available) / }).first(),
  ).toBeVisible()
  await expect(page.getByText('Loading menu…')).toHaveCount(0)
  await screenshot(page, 'staff-menu-loaded.png')
})
