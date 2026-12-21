import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('guest menu shows the seeded demo bar grouped by category', async ({ page }) => {
  await page.goto('/b/demo-bar')

  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByText('Cocktails, cold beer, good company')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Classics' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Beer & Wine' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Zero Proof' })).toBeVisible()

  const negroni = page.getByRole('listitem').filter({ hasText: 'Negroni' })
  await expect(negroni).toBeVisible()
  await expect(negroni).toContainText('$12.00')

  const lager = page.getByRole('listitem').filter({ hasText: 'House Lager' })
  await expect(lager).toBeVisible()
  await expect(lager).toContainText('Sold out')

  const water = page.getByRole('listitem').filter({ hasText: 'Sparkling Water' })
  await expect(water).toBeVisible()
  await expect(water).toContainText('Free')

  const cart = page.getByRole('button', { name: 'Cart' })
  await expect(cart).toBeVisible()
  await expect(cart).toBeDisabled()

  await screenshot(page, 'guest-menu.png')
})

test('guest menu shows not found for an unknown bar', async ({ page }) => {
  await page.goto('/b/does-not-exist')

  await expect(page.getByText('Bar not found')).toBeVisible()
  await screenshot(page, 'guest-menu-not-found.png')
})
