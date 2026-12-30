import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

type E2eOrder = {
  id: string
  guest_name: string
  status: string
  payment_status: string
  total_cents: number
  currency?: string | null
  price_exponent_mode?: string | null
  table_id?: string | null
  table_label?: string | null
  payment_state?: string | null
  checkout_url?: string | null
  expires_at?: string | null
  note: string
  created_at: string
  updated_at: string
  items: Array<{
    id: string
    drink_id: string | null
    drink_name: string
    unit_price_cents: number
    quantity: number
    note: string
  }>
}

const paymentsMe = {
  bar: {
    id: 'demo-bar',
    slug: 'demo-bar',
    name: 'The Home Bar',
    tagline: '',
    currency: 'USD',
    payments_enabled: true,
  },
  role: 'bartender',
  label: 'Demo bartender',
}

function makeUnpaidOrder(id: string, guestName: string, createdAt: string): E2eOrder {
  return {
    id,
    guest_name: guestName,
    status: 'pending',
    payment_status: 'unpaid',
    total_cents: 1200,
    currency: 'USD',
    price_exponent_mode: 'legacy_100',
    table_id: null,
    table_label: null,
    payment_state: null,
    checkout_url: null,
    expires_at: null,
    note: '',
    created_at: createdAt,
    updated_at: createdAt,
    items: [
      {
        id: `${id}-item`,
        drink_id: 'drink-negroni',
        drink_name: 'Negroni',
        unit_price_cents: 1200,
        quantity: 1,
        note: '',
      },
    ],
  }
}

test('staff comps and voids unpaid orders from the queue', async ({ page }) => {
  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  let orders = [
    makeUnpaidOrder('order-comp-guest', 'Comp Guest', '2026-12-29T10:00:00Z'),
    makeUnpaidOrder('order-void-guest', 'Void Guest', '2026-12-29T10:01:00Z'),
  ]
  const paymentRequests: Array<{ id: string; body: unknown }> = []

  await page.route(/\/api\/staff\/me$/, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(paymentsMe),
    })
  })
  await page.route(/\/api\/staff\/orders$/, async (route) => {
    if (route.request().method() === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ orders }),
      })
      return
    }
    await route.continue()
  })
  await page.route(/\/api\/staff\/tables$/, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ tables: [] }),
    })
  })
  await page.route(/\/api\/staff\/orders\/[^/]+\/payment$/, async (route) => {
    const url = new URL(route.request().url())
    const id = url.pathname.split('/')[4]
    const body = JSON.parse(route.request().postData() ?? '{}') as {
      action?: string
      reason?: string
    }
    paymentRequests.push({ id, body })
    const order = orders.find((item) => item.id === id)
    if (!order) {
      await route.fulfill({
        status: 404,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'Order not found' }),
      })
      return
    }
    if (body.action === 'comp') {
      const updated = { ...order, payment_status: 'comped' }
      orders = orders.map((item) => (item.id === id ? updated : item))
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(updated),
      })
      return
    }
    if (body.action === 'void') {
      const updated = { ...order, status: 'cancelled', payment_status: 'void' }
      orders = orders.filter((item) => item.id !== id)
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify(updated),
      })
      return
    }
    await route.fulfill({
      status: 409,
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'Invalid payment transition' }),
    })
  })

  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

  const compCard = page.getByRole('listitem').filter({ hasText: 'Comp Guest' }).last()
  const voidCard = page.getByRole('listitem').filter({ hasText: 'Void Guest' }).last()
  await expect(compCard).toBeVisible()
  await expect(compCard.getByRole('button', { name: 'Comp order for Comp Guest' })).toBeVisible()
  await expect(compCard.getByRole('button', { name: 'Void order for Comp Guest' })).toBeVisible()
  await expect(compCard.getByRole('button', { name: 'Create checkout link' })).toBeVisible()
  await expect(
    compCard.getByRole('button', { name: 'Accept order for Comp Guest' }),
  ).toHaveCount(0)
  await expect(
    compCard.getByRole('button', { name: 'Cancel order for Comp Guest' }),
  ).toHaveCount(0)
  await expect(voidCard.getByRole('button', { name: 'Void order for Void Guest' })).toBeVisible()
  await screenshot(page, 'staff-queue-comp-void-controls.png')

  const voidButton = voidCard.getByRole('button', { name: 'Void order for Void Guest' })
  await voidButton.click()
  const voidDialog = page.getByRole('dialog', { name: 'Void order for Void Guest?' })
  await expect(voidDialog).toBeVisible()
  await page.keyboard.press('Escape')
  await expect(voidDialog).toHaveCount(0)
  await expect(voidButton).toBeFocused()
  expect(paymentRequests).toHaveLength(0)

  await voidButton.click()
  await expect(voidDialog).toBeVisible()
  await page.getByLabel('Reason (optional)').fill('  wrong table  ')
  await screenshot(page, 'staff-queue-comp-void-reason-dialog.png')
  const voidResponse = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' &&
      response.url().endsWith('/api/staff/orders/order-void-guest/payment'),
  )
  await page.getByRole('button', { name: 'Confirm void' }).click()
  expect((await voidResponse).status()).toBe(200)
  await expect(page.getByRole('listitem').filter({ hasText: 'Void Guest' })).toHaveCount(0)
  expect(paymentRequests).toContainEqual({
    id: 'order-void-guest',
    body: { action: 'void', reason: 'wrong table' },
  })
  await screenshot(page, 'staff-queue-after-void.png')

  await compCard.getByRole('button', { name: 'Comp order for Comp Guest' }).click()
  const compDialog = page.getByRole('dialog', { name: 'Comp order for Comp Guest?' })
  await expect(compDialog).toBeVisible()
  await page.getByLabel('Reason (optional)').fill('   ')
  const compResponse = page.waitForResponse(
    (response) =>
      response.request().method() === 'POST' &&
      response.url().endsWith('/api/staff/orders/order-comp-guest/payment'),
  )
  await page.getByRole('button', { name: 'Confirm comp' }).click()
  expect((await compResponse).status()).toBe(200)
  await expect(compCard).toContainText('Payment: Comp')
  await expect(compCard.getByRole('button', { name: 'Accept order for Comp Guest' })).toBeVisible()
  await expect(
    compCard.getByRole('button', { name: 'Comp order for Comp Guest' }),
  ).toHaveCount(0)
  await expect(
    compCard.getByRole('button', { name: 'Void order for Comp Guest' }),
  ).toHaveCount(0)
  expect(paymentRequests).toContainEqual({
    id: 'order-comp-guest',
    body: { action: 'comp', reason: '' },
  })
  await screenshot(page, 'staff-queue-payment-comped.png')
})

test('hides Cancel for paid positive-total orders while keeping it for zero-total paid orders', async ({
  page,
}) => {
  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  const paidPositive = {
    ...makeUnpaidOrder('order-paid-positive', 'Paid Guest', '2026-12-29T10:01:00Z'),
    payment_status: 'paid',
    total_cents: 1200,
  }
  const paidZero = {
    ...makeUnpaidOrder('order-paid-zero', 'Free Paid Guest', '2026-12-29T10:02:00Z'),
    payment_status: 'paid',
    total_cents: 0,
  }

  await page.route(/\/api\/staff\/me$/, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(paymentsMe),
    })
  })
  await page.route(/\/api\/staff\/orders$/, async (route) => {
    if (route.request().method() === 'GET') {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({ orders: [paidPositive, paidZero] }),
      })
      return
    }
    await route.continue()
  })
  await page.route(/\/api\/staff\/tables$/, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ tables: [] }),
    })
  })

  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

  const positiveCard = page
    .getByRole('listitem')
    .filter({ has: page.getByRole('heading', { name: 'Paid Guest', exact: true }) })
  const zeroCard = page
    .getByRole('listitem')
    .filter({ has: page.getByRole('heading', { name: 'Free Paid Guest', exact: true }) })
  await expect(
    positiveCard.getByRole('button', { name: 'Accept order for Paid Guest' }),
  ).toBeVisible()
  await expect(
    positiveCard.getByRole('button', { name: 'Cancel order for Paid Guest' }),
  ).toHaveCount(0)
  await expect(
    zeroCard.getByRole('button', { name: 'Cancel order for Free Paid Guest' }),
  ).toBeVisible()
  await expect(
    zeroCard.getByRole('button', { name: 'Accept order for Free Paid Guest' }),
  ).toBeVisible()
  await screenshot(page, 'staff-queue-paid-cancel-hidden.png')
})

test('staff sees the server detail on a 409 order action after refresh', async ({ page }) => {
  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  const zeroTotalPaidOrder = {
    ...makeUnpaidOrder('order-paid-guest', 'Paid Guest', '2026-12-29T10:02:00Z'),
    payment_status: 'paid',
    total_cents: 0,
  }
  const positiveTotalPaidOrder = { ...zeroTotalPaidOrder, total_cents: 1200 }
  let orderGets = 0

  await page.route(/\/api\/staff\/me$/, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify(paymentsMe),
    })
  })
  await page.route(/\/api\/staff\/orders$/, async (route) => {
    if (route.request().method() === 'GET') {
      orderGets += 1
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          orders: [orderGets === 1 ? zeroTotalPaidOrder : positiveTotalPaidOrder],
        }),
      })
      return
    }
    await route.continue()
  })
  await page.route(/\/api\/staff\/tables$/, async (route) => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({ tables: [] }),
    })
  })
  await page.route(/\/api\/staff\/orders\/order-paid-guest$/, async (route) => {
    if (route.request().method() === 'PATCH') {
      await route.fulfill({
        status: 409,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'Paid orders cannot be cancelled' }),
      })
      return
    }
    await route.continue()
  })

  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
  const card = page.getByRole('listitem').filter({ hasText: 'Paid Guest' }).last()
  const cancel = card.getByRole('button', { name: 'Cancel order for Paid Guest' })
  await expect(cancel).toBeVisible()

  page.once('dialog', (dialog) => {
    expect(dialog.message()).toBe('Cancel order for Paid Guest?')
    void dialog.accept()
  })
  await cancel.click()

  const alert = page.getByRole('alert')
  await expect(alert).toContainText('Paid orders cannot be cancelled')
  await expect.poll(() => orderGets).toBeGreaterThanOrEqual(2)
  await expect(alert).toContainText('Paid orders cannot be cancelled')
  await expect(card).toBeVisible()
  await expect(
    card.getByRole('button', { name: 'Cancel order for Paid Guest' }),
  ).toHaveCount(0)
  await screenshot(page, 'staff-queue-payment-409-detail.png')
})
