import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('guest cart changes are announced in a polite live region', async ({ page }) => {
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()

  const live = page.getByRole('status', { name: 'Cart updates' })
  await expect(live).toBeAttached()
  await expect(live).toHaveText('')

  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await expect(live).toHaveText('Negroni added. Cart: 1 item, $12.00.')
  await expect(page.getByRole('button', { name: 'Add Negroni' })).toBeFocused()
  await page.getByRole('button', { name: 'Add Margarita' }).click()
  await expect(live).toHaveText('Margarita added. Cart: 2 items, $23.00.')
  await screenshot(page, 'guest-cart-announcement-added.png')

  await page.getByRole('button', { name: 'Cart (2)' }).click()
  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()
  await page.getByRole('button', { name: 'Increase Negroni' }).click()
  await expect(live).toHaveText('Negroni quantity 2. Cart: 3 items, $35.00.')
  await expect(page.getByRole('button', { name: 'Increase Negroni' })).toBeFocused()
  await page.getByRole('button', { name: 'Decrease Margarita' }).click()
  await expect(live).toHaveText('Margarita removed. Cart: 2 items, $24.00.')
  await screenshot(page, 'guest-cart-announcement-stepper.png')

  await page.getByRole('button', { name: 'Decrease Negroni' }).click()
  await expect(live).toHaveText('Negroni quantity 1. Cart: 1 item, $12.00.')
  await page.getByRole('button', { name: 'Decrease Negroni' }).click()
  await expect(live).toHaveText('Negroni removed. Cart is empty.')
  await expect(dialog).toHaveCount(0)
  await screenshot(page, 'guest-cart-announcement-empty.png')
})
