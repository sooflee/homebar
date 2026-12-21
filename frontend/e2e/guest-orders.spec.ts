import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

const DEMO_TOKEN_SCRIPT = () => {
  localStorage.setItem('homebar_guest_token', 'demo-guest-token')
}

const FRESH_TOKEN_SCRIPT = () => {
  localStorage.setItem('homebar_guest_token', 'fresh-guest-token')
}

test('guest follows their orders from the menu and sees status states', async ({ page }) => {
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar')

  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await page.getByRole('link', { name: 'My orders' }).click()

  await expect(page).toHaveURL('/b/demo-bar/orders')
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()

  const preparingCard = page.locator('.order-card').filter({ hasText: 'Negroni' })
  await expect(preparingCard).toBeVisible()
  await expect(preparingCard.locator('.order-status-badge')).toHaveText('Preparing')
  await expect(preparingCard).toContainText('Negroni × 1')
  await expect(preparingCard).toContainText('Margarita × 1')
  await expect(preparingCard).toContainText('extra orange')
  await expect(preparingCard).toContainText('No ice please')
  await expect(preparingCard).toContainText('Total $23.00')
  const preparingHistory = preparingCard.locator('.order-history-entry')
  await expect(preparingHistory).toHaveCount(3)
  await expect(preparingCard.locator('.order-history')).toContainText('Accepted')
  await expect(preparingCard.locator('.order-history')).toContainText('guest')
  await expect(preparingCard.locator('.order-history')).toContainText('staff')
  await expect(preparingCard.locator('time')).toHaveCount(3)

  const servedCard = page.locator('.order-card').filter({ hasText: 'Sparkling Water' })
  await expect(servedCard).toBeVisible()
  await expect(servedCard.locator('.order-status-badge')).toHaveText('Served')
  await expect(servedCard).toContainText('Sparkling Water × 2')
  await expect(servedCard).toContainText('Total Free')
  await expect(servedCard.locator('.order-history-entry')).toHaveCount(5)

  await expect(page.getByText('Red Wine')).toHaveCount(0)
  await screenshot(page, 'guest-orders-status.png')
})

test('order status updates while polling an active order', async ({ page }) => {
  let calls = 0
  let firstCallAt: number | undefined
  await page.route(/\/api\/bars\/demo-bar\/orders\?guest_token=/, async (route) => {
    calls += 1
    // React StrictMode double-invokes effects in dev, so the initial mount can issue two
    // requests before the first poll; keep the first response window "preparing" and let
    // the 3s poll return "ready".
    firstCallAt ??= Date.now()
    const status = Date.now() - firstCallAt < 1500 ? 'preparing' : 'ready'
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        orders: [
          {
            id: 'order-poll',
            guest_name: 'Alex',
            status,
            payment_status: 'not_required',
            total_cents: 1200,
            note: '',
            created_at: '2026-12-21T00:10:00Z',
            updated_at: '2026-12-21T00:14:00Z',
            items: [
              {
                id: 'item-poll',
                drink_id: 'drink-negroni',
                drink_name: 'Negroni',
                unit_price_cents: 1200,
                quantity: 1,
                note: '',
              },
            ],
            status_history: [
              {
                id: 'event-pending',
                status: 'pending',
                actor_role: 'guest',
                created_at: '2026-12-21T00:10:00Z',
              },
              {
                id: 'event-preparing',
                status: 'preparing',
                actor_role: 'staff',
                created_at: '2026-12-21T00:14:00Z',
              },
            ],
          },
        ],
      }),
    })
  })
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar/orders')

  await expect(page.locator('.order-status-badge')).toHaveText('Preparing')
  await expect(page.locator('.order-status-badge')).toHaveText('Ready', { timeout: 10_000 })
  expect(calls).toBeGreaterThanOrEqual(2)
  await screenshot(page, 'guest-orders-ready.png')
})

test('guest with no orders sees the empty state and a way back to the menu', async ({
  page,
}) => {
  await page.addInitScript(FRESH_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar/orders')

  await expect(page.getByText('No orders yet')).toBeVisible()
  const backLink = page.getByRole('link', { name: 'Back to menu' })
  await expect(backLink).toBeVisible()
  await expect(backLink).toHaveAttribute('href', '/b/demo-bar')
  await screenshot(page, 'guest-orders-empty.png')
  await backLink.click()
  await expect(page).toHaveURL('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
})

test('unknown bar shows not found on the orders page', async ({ page }) => {
  await page.goto('/b/does-not-exist/orders')

  await expect(page.getByRole('heading', { name: 'Bar not found' })).toBeVisible()
  await screenshot(page, 'guest-orders-not-found.png')
})
