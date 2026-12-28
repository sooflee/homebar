import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('guest builds a cart, submits an order, and sees the success state', async ({ page }) => {
  await page.goto('/b/demo-bar')

  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add House Lager' })).toHaveCount(0)

  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await page.getByRole('button', { name: 'Add Margarita' }).click()

  const cartButton = page.getByRole('button', { name: 'Cart (2)' })
  await expect(cartButton).toBeEnabled()
  await cartButton.click()

  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()
  await expect(dialog).toContainText('Negroni')
  await expect(dialog).toContainText('Margarita')
  await expect(dialog).toContainText('$23.00')

  await page.getByLabel('Note for Negroni (optional)').fill('no ice')
  await page.getByRole('button', { name: 'Increase Negroni' }).click()
  await expect(dialog).toContainText('$35.00')
  await expect(page.getByLabel('Note for Negroni (optional)')).toHaveValue('no ice')

  await page.getByRole('button', { name: 'Decrease Margarita' }).click()
  await expect(dialog).not.toContainText('Margarita')
  await expect(dialog).toContainText('$24.00')

  await page.getByLabel('Name (optional)').fill('Alex')
  await page.getByLabel('Order note (optional)').fill('No ice please')
  await screenshot(page, 'guest-cart.png')
  await screenshot(page, 'guest-cart-item-note.png')

  await page.getByRole('button', { name: 'Place order' }).click()

  const success = page.getByRole('status', { name: 'Order confirmation' })
  await expect(success).toBeVisible()
  await expect(success.getByRole('heading', { name: 'Order placed' })).toBeVisible()
  await expect(success).toContainText('Status: Pending')
  await expect(success).toContainText('Total: $24.00')
  await expect(success).toContainText('Guest: Alex')
  await expect(success).toContainText('2 × Negroni')
  await expect(success).toContainText('Note: no ice')
  await expect(success).toContainText('Note: No ice please')
  await expect(success).not.toContainText('Margarita')
  await expect(page.getByRole('button', { name: 'Cart', exact: true })).toBeDisabled()

  const token = await page.evaluate(() => localStorage.getItem('homebar_guest_token'))
  expect(token).toBeTruthy()
  await screenshot(page, 'guest-order-success.png')

  const track = success.getByRole('link', { name: 'Track order' })
  await expect(track).toHaveAttribute('href', '/b/demo-bar/orders')
  await track.click()

  await expect(page).toHaveURL(/\/b\/demo-bar\/orders$/)
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  const newOrderCard = page.locator('.order-card').first()
  await expect(newOrderCard.locator('.order-status-badge')).toHaveText('Pending')
  await expect(newOrderCard).toContainText('no ice')
  await screenshot(page, 'guest-order-tracked.png')
  await screenshot(page, 'guest-order-item-note.png')
})

test('guest sees a server error and keeps the cart when ordering fails', async ({ page }) => {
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
  await page.getByRole('button', { name: 'Place order' }).click()

  await expect(page.getByRole('alert')).toContainText('Drink is not available')
  await expect(dialog).toBeVisible()
  await expect(dialog).toContainText('Negroni')
  await screenshot(page, 'guest-order-error.png')
})

test('guest sees the unavailable drink named and the menu refreshed after a 409', async ({
  page,
}) => {
  let menuRequests = 0
  let staleMenu = false
  await page.route('**/api/bars/demo-bar', async (route) => {
    menuRequests += 1
    const response = await route.fetch()
    const body = (await response.json()) as {
      drinks: Array<{ id: string; is_available: boolean }>
    }
    if (staleMenu) {
      body.drinks = body.drinks.map((drink) =>
        drink.id === 'drink-negroni' ? { ...drink, is_available: false } : drink,
      )
    }
    await route.fulfill({ response, json: body })
  })
  await page.route('**/api/bars/demo-bar/orders', async (route) => {
    await route.fulfill({
      status: 409,
      contentType: 'application/json',
      body: JSON.stringify({
        detail: 'Negroni is not available',
        unavailable_drink_ids: ['drink-negroni'],
      }),
    })
  })

  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add Negroni' })).toBeVisible()
  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await page.getByRole('button', { name: 'Add Margarita' }).click()
  await page.getByRole('button', { name: 'Cart (2)' }).click()

  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()
  const menuRequestsBeforeOrder = menuRequests
  staleMenu = true
  await page.getByRole('button', { name: 'Place order' }).click()

  await expect(page.getByRole('alert')).toHaveText(
    'Negroni is not available. Removed from cart.',
  )
  await expect(dialog.locator('.cart-line-name')).toHaveText(['Margarita'])
  await expect(dialog.locator('.cart-total')).toHaveText('$11.00')
  await expect.poll(() => menuRequests).toBeGreaterThan(menuRequestsBeforeOrder)
  await screenshot(page, 'guest-order-unavailable-error.png')

  await page.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('button', { name: 'Add Negroni' })).toHaveCount(0)
  const negroniRow = page.locator('li.drink', { hasText: 'Negroni' })
  await expect(negroniRow).toContainText('Sold out')
  await screenshot(page, 'guest-order-unavailable-menu.png')
})
