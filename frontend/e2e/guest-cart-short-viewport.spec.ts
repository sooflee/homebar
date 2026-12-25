import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test.use({ viewport: { width: 320, height: 568 } })

test('Place order stays visible at 320x568 with two cart items and details scroll inside the dialog', async ({
  page,
}) => {
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()

  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await page.getByRole('button', { name: 'Add Margarita' }).click()
  await page.getByRole('button', { name: 'Cart (2)' }).click()

  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()

  const placeOrder = dialog.getByRole('button', { name: 'Place order' })
  await expect(placeOrder).toBeInViewport()
  const placeOrderBox = await placeOrder.boundingBox()
  expect(placeOrderBox).not.toBeNull()
  expect(placeOrderBox!.y).toBeGreaterThanOrEqual(0)
  expect(placeOrderBox!.y + placeOrderBox!.height).toBeLessThanOrEqual(568)
  await screenshot(page, 'guest-cart-short-viewport.png')

  const body = dialog.locator('.cart-dialog-body')
  await expect(body).toBeVisible()
  const bodySize = await body.evaluate((element) => ({
    scrollHeight: element.scrollHeight,
    clientHeight: element.clientHeight,
  }))
  expect(bodySize.scrollHeight).toBeGreaterThan(bodySize.clientHeight)

  const negroniNote = page.getByLabel('Note for Negroni (optional)')
  await negroniNote.scrollIntoViewIfNeeded()
  await negroniNote.fill('no ice')
  await expect(negroniNote).toHaveValue('no ice')

  const orderNote = page.getByLabel('Order note (optional)')
  await orderNote.scrollIntoViewIfNeeded()
  await orderNote.fill('For the patio')
  await expect(orderNote).toHaveValue('For the patio')

  await expect(placeOrder).toBeInViewport()
  await screenshot(page, 'guest-cart-short-viewport-scrolled.png')

  const dialogSize = await dialog.evaluate((element) => ({
    scrollWidth: element.scrollWidth,
    clientWidth: element.clientWidth,
  }))
  expect(dialogSize.scrollWidth).toBeLessThanOrEqual(dialogSize.clientWidth)
  const pageScrollWidth = await page.evaluate(() => document.documentElement.scrollWidth)
  const pageClientWidth = await page.evaluate(() => document.documentElement.clientWidth)
  expect(pageScrollWidth).toBeLessThanOrEqual(pageClientWidth)
})

test('order error stays visible above the pinned action at 320x568', async ({ page }) => {
  await page.route('**/api/bars/demo-bar/orders', async (route) => {
    await route.fulfill({
      status: 409,
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'Drink is not available' }),
    })
  })

  await page.goto('/b/demo-bar')
  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await page.getByRole('button', { name: 'Cart (1)' }).click()

  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()
  await dialog.getByRole('button', { name: 'Place order' }).click()

  const alert = page.getByRole('alert')
  await expect(alert).toBeVisible()
  await expect(alert).toContainText('Drink is not available')
  await expect(alert).toBeInViewport()
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('button', { name: 'Place order' })).toBeInViewport()
  await screenshot(page, 'guest-cart-short-viewport-error.png')
})
