import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

const DEMO_TOKEN_SCRIPT = () => {
  localStorage.setItem('homebar_guest_token', 'demo-guest-token')
}

const ORDER_ITEM = {
  id: 'item-negroni',
  drink_id: 'drink-negroni',
  drink_name: 'Negroni',
  unit_price_cents: 1200,
  quantity: 1,
  note: '',
}

function makeOrder(
  id: string,
  guestName: string,
  paymentStatus: string,
  status = 'served',
) {
  return {
    id,
    guest_name: guestName,
    status,
    payment_status: paymentStatus,
    total_cents: 1200,
    note: '',
    created_at: '2026-12-21T00:10:00Z',
    updated_at: '2026-12-21T00:14:00Z',
    items: [ORDER_ITEM],
    status_history: [],
  }
}

test('payments disabled keeps payment UI hidden and makes no payment requests', async ({
  page,
}) => {
  const requests: string[] = []
  page.on('request', (request) => requests.push(request.url()))

  await page.route(/\/api\/bars\/demo-bar\/orders$/, async (route) => {
    await route.fulfill({
      status: 201,
      contentType: 'application/json',
      body: JSON.stringify(makeOrder('order-flag-off', '', 'not_required', 'pending')),
    })
  })
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar')

  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await page.getByRole('button', { name: 'Cart (1)' }).click()
  await page.getByRole('button', { name: 'Place order' }).click()

  const confirmation = page.locator('.order-success')
  await expect(confirmation).toBeVisible()
  await expect(confirmation.locator('.order-success-payment')).toHaveCount(0)
  await expect(confirmation).not.toContainText('Payment:')

  await page.getByRole('link', { name: 'Track order' }).click()
  await expect(page).toHaveURL('/b/demo-bar/orders')
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  await expect(page.locator('.order-card').first()).toBeVisible()
  await expect(page.locator('.order-payment')).toHaveCount(0)
  await expect(page.locator('.orders-list')).not.toContainText('Payment:')
  await screenshot(page, 'guest-payment-off.png')

  expect(requests.filter((url) => /checkout|stripe|payment/i.test(url))).toEqual([])
})

test('payments enabled shows labeled payment status and refreshes it on poll', async ({
  page,
}) => {
  let paid = false
  await page.route(/\/api\/bars\/demo-bar$/, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        bar: {
          slug: 'demo-bar',
          name: 'The Home Bar',
          tagline: '',
          currency: 'USD',
          payments_enabled: true,
        },
        categories: [],
        drinks: [],
      }),
    })
  })
  await page.route(/\/api\/bars\/demo-bar\/orders\?guest_token=/, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        orders: [
          makeOrder(
            'order-unpaid',
            'Alex Rivera',
            paid ? 'paid' : 'unpaid',
            'preparing',
          ),
          makeOrder('order-paid', 'Blake Chen', 'paid'),
          makeOrder('order-comped', 'Casey Patel', 'comped'),
          makeOrder('order-void', 'Drew Kim', 'void'),
        ],
      }),
    })
  })
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar/orders')

  const cardFor = (name: string) => page.locator('.order-card').filter({ hasText: name })
  const unpaidCard = cardFor('Alex Rivera')
  await expect(unpaidCard.locator('.order-payment')).toHaveText('Payment: Unpaid')
  await expect(cardFor('Blake Chen').locator('.order-payment')).toHaveText('Payment: Paid')
  await expect(cardFor('Casey Patel').locator('.order-payment')).toHaveText('Payment: Comp')
  await expect(cardFor('Drew Kim').locator('.order-payment')).toHaveText('Payment: Void')
  await screenshot(page, 'guest-orders-payment-statuses.png')

  paid = true
  await expect(unpaidCard.locator('.order-payment')).toHaveText('Payment: Paid', {
    timeout: 10_000,
  })
  await screenshot(page, 'guest-orders-payment-updated.png')
})

test('payments enabled shows payment status on the order confirmation card', async ({
  page,
}) => {
  await page.route(/\/api\/bars\/demo-bar$/, async (route) => {
    const response = await route.fetch()
    const body = await response.json()
    body.bar.payments_enabled = true
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(body),
    })
  })
  await page.route(/\/api\/bars\/demo-bar\/orders$/, async (route) => {
    await route.fulfill({
      status: 201,
      contentType: 'application/json',
      body: JSON.stringify(makeOrder('order-confirm', '', 'unpaid', 'pending')),
    })
  })
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar')

  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await page.getByRole('button', { name: 'Cart (1)' }).click()
  await page.getByRole('button', { name: 'Place order' }).click()

  const confirmation = page.locator('.order-success')
  await expect(confirmation).toBeVisible()
  await expect(confirmation.locator('.order-success-payment')).toHaveText('Payment: Unpaid')
  await screenshot(page, 'guest-confirmation-payment-unpaid.png')
})
