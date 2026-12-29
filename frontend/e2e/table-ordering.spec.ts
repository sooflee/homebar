import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

import { screenshot } from './helpers'

async function expectNoSeriousAxeViolations(page: Page, surface: string): Promise<void> {
  const results = await new AxeBuilder({ page }).analyze()
  const blocking = results.violations.filter(
    (violation) => violation.impact === 'critical' || violation.impact === 'serious',
  )
  const details = blocking
    .map((violation) => {
      const targets = violation.nodes.map((node) => node.target.join(' ')).join(', ')
      return `${violation.impact}:${violation.id} — ${violation.help} (${targets})`
    })
    .join('\n')
  expect(
    blocking,
    `${surface} has critical/serious axe violations:\n${details}`,
  ).toEqual([])
}

test('guest scans a table QR, orders, and tracks the table order', async ({ page }) => {
  const suffix = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
  const guestName = `Table Guest ${suffix}`
  await page.goto('/t/demo-table-token')

  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByText('Table 4')).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'table menu')
  await screenshot(page, 'table-menu.png')

  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await page.getByRole('button', { name: 'Add Margarita' }).click()
  await page.getByRole('button', { name: 'Cart (2)' }).click()

  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()
  await expect(dialog).toContainText('$23.00')
  await page.getByLabel('Name (optional)').fill(guestName)
  await screenshot(page, 'table-cart.png')

  await page.getByRole('button', { name: 'Place order' }).click()

  const success = page.getByRole('status', { name: 'Order confirmation' })
  await expect(success).toBeVisible()
  await expect(success.getByRole('heading', { name: 'Order placed' })).toBeVisible()
  await expect(success).toContainText('Table 4')
  await expect(success).toContainText('Status: Pending')
  await expect(success).toContainText('Total: $23.00')
  await expect(success).toContainText(`Guest: ${guestName}`)
  await expect(success).toContainText('1 × Negroni')
  await expect(success).toContainText('1 × Margarita')

  const token = await page.evaluate(() => localStorage.getItem('homebar_guest_token'))
  expect(token).toBeTruthy()
  await expectNoSeriousAxeViolations(page, 'table order confirmation')
  await screenshot(page, 'table-order-success.png')

  const track = success.getByRole('link', { name: 'Track order' })
  await expect(track).toHaveAttribute('href', '/t/demo-table-token/orders')
  await track.click()

  await expect(page).toHaveURL(/\/t\/demo-table-token\/orders$/)
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  await expect(page.locator('.orders-table')).toHaveText('Table 4')
  const newOrderCard = page.locator('.order-card').first()
  await expect(newOrderCard).toContainText('Table 4')
  await expect(newOrderCard.locator('.order-status-badge')).toHaveText('Pending')
  await expect(newOrderCard).toContainText('Negroni')
  await expectNoSeriousAxeViolations(page, 'table orders page')
  await screenshot(page, 'table-order-tracked.png')

  // Staff sees the table order in the live queue and can filter to the table.
  const staffLogin = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(staffLogin.status()).toBe(200)
  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Table sessions' })).toBeVisible()
  const tableFilter = page.getByLabel('Filter by table')
  await tableFilter.selectOption({ label: 'Table 4' })
  const tableOrderCard = page
    .getByRole('listitem')
    .filter({ hasText: guestName })
    .filter({ hasText: 'Table 4' })
    .filter({ hasText: 'Negroni' })
  await expect(tableOrderCard).toBeVisible()
  await expect(tableOrderCard.locator('.queue-table')).toHaveText('Table 4')
  await expect(tableOrderCard).toContainText('Margarita')
  await expectNoSeriousAxeViolations(page, 'staff table-scoped queue')
  await screenshot(page, 'table-ordering-staff-queue.png')

  // Admin sees the table's QR preview and public table URL.
  const adminLogin = await page.request.post('/api/auth/login', {
    data: { email: 'demo@example.com', password: 'demo-password' },
  })
  expect(adminLogin.status()).toBe(200)
  await page.goto('/admin/tables/qr')
  await expect(page.getByRole('heading', { name: 'Table QR codes' })).toBeVisible()
  await expect(page.getByRole('radio', { name: 'Table 4' })).toBeChecked()
  await expect(page.getByRole('img', { name: 'QR code for table 4' })).toBeVisible()
  await expect(page.getByText(/\/t\/demo-table-token$/)).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'admin table QR view')
  await screenshot(page, 'table-ordering-admin-qr.png')
})

test('invalid and inactive table QR show unavailable state with recovery link', async ({
  page,
}) => {
  await page.goto('/t/not-a-real-table-token')
  await expect(page.getByRole('heading', { name: 'Table unavailable' })).toBeVisible()
  await expect(page.getByText(/invalid or no longer active/)).toBeVisible()
  await expect(page.getByRole('link', { name: 'Back to Opentap' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'table unavailable state')
  await screenshot(page, 'table-unavailable-invalid.png')

  await page.goto('/t/demo-table-inactive-token')
  await expect(page.getByRole('heading', { name: 'Table unavailable' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Back to Opentap' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'inactive table QR state')
  await screenshot(page, 'table-unavailable-inactive.png')
})

test('legacy guest link stays tableless and works with payments off', async ({ page }) => {
  const suffix = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
  const guestName = `Legacy Guest ${suffix}`

  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.locator('.menu-table')).toHaveCount(0)

  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await page.getByRole('button', { name: 'Cart (1)' }).click()
  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()
  await page.getByLabel('Name (optional)').fill(guestName)
  await page.getByRole('button', { name: 'Place order' }).click()

  const success = page.getByRole('status', { name: 'Order confirmation' })
  await expect(success).toBeVisible()
  await expect(success).toContainText(`Guest: ${guestName}`)
  await expect(success).not.toContainText('Table')
  await expect(success).not.toContainText('Payment')
  await expectNoSeriousAxeViolations(page, 'legacy guest order confirmation')

  const token = await page.evaluate(() => localStorage.getItem('homebar_guest_token'))
  expect(token).toBeTruthy()
  const response = await page.request.get('/api/bars/demo-bar/orders', {
    params: { guest_token: token as string },
  })
  expect(response.status()).toBe(200)
  const body = (await response.json()) as {
    orders: Array<{
      guest_name: string
      table_id: string | null
      table_label: string | null
    }>
  }
  const order = body.orders.find((item) => item.guest_name === guestName)
  expect(order).toBeTruthy()
  expect(order!.table_id).toBeNull()
  expect(order!.table_label).toBeNull()
  await screenshot(page, 'table-legacy-order-success.png')
})

test('table menu shows a polite empty state when there are no drinks', async ({ page }) => {
  await page.route('**/api/bars/_tables/demo-table-token', async (route) => {
    const response = await route.fetch()
    const body = (await response.json()) as { categories: unknown[]; drinks: unknown[] }
    body.categories = []
    body.drinks = []
    await route.fulfill({ response, json: body })
  })

  await page.goto('/t/demo-table-token')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByText('Table 4')).toBeVisible()
  await expect(page.getByText('No menu items yet — check back soon.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Cart', exact: true })).toHaveCount(0)
  await screenshot(page, 'table-menu-empty.png')
})

test('table menu shows an error state and recovers on retry', async ({ page }) => {
  let fail = true
  await page.route('**/api/bars/_tables/demo-table-token', async (route) => {
    if (fail) {
      await route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'Server error' }),
      })
      return
    }
    await route.continue()
  })

  await page.goto('/t/demo-table-token')
  await expect(page.getByRole('heading', { name: 'Could not load menu' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Back to Opentap' })).toBeVisible()
  await screenshot(page, 'table-menu-error.png')

  fail = false
  await page.getByRole('button', { name: 'Retry' }).click()
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByText('Table 4')).toBeVisible()
  await screenshot(page, 'table-menu-retry.png')
})

test('guest can start payment for an unpaid table order from My orders', async ({
  page,
}) => {
  const suffix = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
  const guestName = `Pay Guest ${suffix}`
  const secondGuestName = `Second Guest ${suffix}`
  const order = {
    id: `order-pay-${suffix}`,
    guest_name: guestName,
    status: 'preparing',
    payment_status: 'unpaid',
    payment_state: null,
    total_cents: 1200,
    currency: 'USD',
    price_exponent_mode: 'legacy_100',
    table_id: 'table-demo-4',
    table_label: '4',
    note: '',
    created_at: '2026-12-29T06:00:00Z',
    updated_at: '2026-12-29T06:05:00Z',
    items: [
      {
        id: `item-pay-${suffix}`,
        drink_id: 'drink-negroni',
        drink_name: 'Negroni',
        unit_price_cents: 1200,
        quantity: 1,
        note: '',
      },
    ],
    status_history: [],
  }
  const secondOrder = {
    ...order,
    id: `order-pay-two-${suffix}`,
    guest_name: secondGuestName,
    total_cents: 900,
    created_at: '2026-12-29T06:10:00Z',
    items: [
      {
        id: `item-pay-two-${suffix}`,
        drink_id: 'drink-margarita',
        drink_name: 'Margarita',
        unit_price_cents: 900,
        quantity: 1,
        note: '',
      },
    ],
  }
  const checkoutUrl = `https://checkout.example/session-${suffix}`

  await page.route(/\/api\/bars\/_tables\/demo-table-token$/, async (route) => {
    const response = await route.fetch()
    const body = (await response.json()) as {
      bar: { payments_enabled: boolean }
    }
    body.bar.payments_enabled = true
    await route.fulfill({ response, json: body })
  })
  await page.route(
    /\/api\/bars\/_tables\/demo-table-token\/orders\?guest_token=/,
    async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ orders: [order, secondOrder] }),
      })
    },
  )
  await page.route(
    /\/api\/bars\/_tables\/demo-table-token\/orders\/[^/]+\/checkout-session$/,
    async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          payment_session_id: 'session-pay',
          provider: 'stub',
          checkout_url: checkoutUrl,
          expires_at: '2099-01-01T00:00:00Z',
          amount_cents: 1200,
          currency: 'USD',
        }),
      })
    },
  )
  await page.route('https://checkout.example/**', async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'text/html',
      body: '<!doctype html><title>Checkout</title><h1>Checkout</h1>',
    })
  })
  await page.addInitScript(() => {
    localStorage.setItem('homebar_guest_token', 'demo-guest-token')
  })

  const checkoutRequest = page.waitForRequest(
    (request) =>
      request.method() === 'POST' &&
      new RegExp(
        `/api/bars/_tables/demo-table-token/orders/${order.id}/checkout-session$`,
      ).test(request.url()),
  )

  await page.goto('/t/demo-table-token/orders')
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  const card = page.locator('.order-card').filter({ hasText: guestName })
  await expect(card.locator('.order-payment')).toHaveText('Payment: Unpaid')
  const payButton = card.getByRole('button', { name: /^Pay now: / })
  await expect(payButton).toBeVisible()
  await expect(payButton).toHaveAccessibleName(
    new RegExp(`^Pay now: Order for ${guestName} \\(Negroni × 1\\) placed `),
  )
  const secondButton = page
    .locator('.order-card')
    .filter({ hasText: secondGuestName })
    .getByRole('button', { name: /^Pay now: / })
  await expect(secondButton).toHaveAccessibleName(
    new RegExp(`^Pay now: Order for ${secondGuestName} \\(Margarita × 1\\) placed `),
  )
  const payLabels = [
    await payButton.getAttribute('aria-label'),
    await secondButton.getAttribute('aria-label'),
  ]
  expect(payLabels[0]).not.toBe(payLabels[1])
  await expectNoSeriousAxeViolations(page, 'unpaid guest order pay state')
  await screenshot(page, 'guest-pay-order.png')

  await payButton.click()
  const request = await checkoutRequest
  expect(request.postDataJSON()).toEqual({ guest_token: 'demo-guest-token' })
  await expect(page).toHaveURL(checkoutUrl)
})
