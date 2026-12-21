import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

// North-star "party rehearsal": a guest lands, enters a bar code, orders drinks, and tracks
// the order. Extend this journey as staff queue / admin features ship (staff serves order,
// admin sees history) so it always represents the real end-to-end party flow.
test('golden path: guest orders drinks from the landing page and tracks the order', async ({
  page,
  request,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })

  // 1. Landing: enter the bar code and open the menu.
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Homebar' })).toBeVisible()
  await page.getByLabel('Bar code').fill('demo-bar')
  await page.getByRole('button', { name: 'Open menu' }).click()
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()

  // 2. Add drinks and place an order.
  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await page.getByRole('button', { name: 'Add Margarita' }).click()
  await page.getByRole('button', { name: 'Cart (2)' }).click()
  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await dialog.getByLabel('Name (optional)').fill('Golden Guest')
  await dialog.getByRole('button', { name: 'Place order' }).click()
  const success = page.getByRole('status')
  await expect(success.getByRole('heading', { name: 'Order placed' })).toBeVisible()
  await expect(success).toContainText('Total: $23.00')
  await screenshot(page, 'golden-path-order-placed.png')

  // 3. Server-side order snapshot: pending, payment not required (free now), totals + items.
  const token = await page.evaluate(() => localStorage.getItem('homebar_guest_token'))
  expect(token).toBeTruthy()
  const apiOrders = await request.get(
    `/api/bars/demo-bar/orders?guest_token=${encodeURIComponent(token ?? '')}`,
  )
  expect(apiOrders.ok()).toBeTruthy()
  const data = await apiOrders.json()
  const newest = data.orders[0]
  expect(newest).toMatchObject({
    status: 'pending',
    payment_status: 'not_required',
    total_cents: 2300,
    guest_name: 'Golden Guest',
  })
  expect(
    newest.items.map((item: { drink_name: string; unit_price_cents: number; quantity: number }) => [
      item.drink_name,
      item.unit_price_cents,
      item.quantity,
    ]),
  ).toEqual([
    ['Negroni', 1200, 1],
    ['Margarita', 1100, 1],
  ])

  // 4. My orders page shows the live pending order.
  await page.getByRole('link', { name: 'My orders' }).click()
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  const card = page.locator('.order-card').filter({ hasText: 'Negroni' }).first()
  await expect(card.locator('.order-status-badge')).toHaveText('Pending')
  await screenshot(page, 'golden-path-my-orders.png')
})
