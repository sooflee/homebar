import { expect, test, type BrowserContext, type Page, type Route } from '@playwright/test'

import { screenshot } from './helpers'

function uniqueId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
}

async function fulfillJson(route: Route, status: number, body: unknown): Promise<void> {
  await route.fulfill({
    status,
    contentType: 'application/json',
    body: JSON.stringify(body),
  })
}

async function signupAdmin(
  context: BrowserContext,
  id: string,
): Promise<{ slug: string }> {
  const slug = `payments-bar-${id}`
  const response = await context.request.post('/api/auth/signup', {
    data: {
      email: `payments-${id}@example.com`,
      password: 'password123',
      bar_name: `Payments Bar ${id}`,
      slug,
    },
  })
  expect(response.status()).toBe(201)
  return { slug }
}

async function addDrink(
  context: BrowserContext,
  name: string,
  priceCents: number,
  categoryId: string,
): Promise<string> {
  const response = await context.request.post('/api/staff/menu/drinks', {
    data: {
      name,
      category_id: categoryId,
      description: '',
      price_cents: priceCents,
      is_available: true,
      sort_order: 0,
    },
  })
  expect(response.status()).toBe(201)
  return ((await response.json()) as { drink: { id: string } }).drink.id
}

async function createMenu(
  context: BrowserContext,
): Promise<{ sakeId: string }> {
  const categoryResponse = await context.request.post('/api/staff/menu/categories', {
    data: { name: 'Drinks', sort_order: 0 },
  })
  expect(categoryResponse.status()).toBe(201)
  const categoryId = ((await categoryResponse.json()) as { category: { id: string } }).category.id
  const sakeId = await addDrink(context, 'Sake', 1200, categoryId)
  await addDrink(context, 'Water', 0, categoryId)
  return { sakeId }
}

async function loadBar(page: Page): Promise<{
  currency: string
  payments_enabled: boolean
  price_exponent_mode: string
  price_reentry_pending: boolean
  menu_version: number
}> {
  const response = await page.request.get('/api/admin/bar')
  expect(response.status()).toBe(200)
  return (await response.json()) as {
    currency: string
    payments_enabled: boolean
    price_exponent_mode: string
    price_reentry_pending: boolean
    menu_version: number
  }
}

test('admin completes required JPY price re-entry, recovers from stale menu, and handles enable 409', async ({
  context,
  page,
}) => {
  const id = uniqueId()
  await signupAdmin(context, id)
  const { sakeId } = await createMenu(context)

  await page.goto('/admin/settings')
  await expect(page.getByRole('heading', { name: 'Restaurant settings' })).toBeVisible()
  await page.getByLabel('Currency').fill('JPY')
  const warning = page.locator('#settings-currency-change')
  await expect(warning).toBeVisible()
  await expect(warning).toContainText('USD to JPY changes the number of decimal places used for prices')
  await expect(warning).not.toContainText('exponent groups')
  await screenshot(page, 'admin-settings-currency-exponent-warning.png')
  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByRole('status')).toHaveText('Settings saved.')

  const pendingBar = await loadBar(page)
  expect(pendingBar.currency).toBe('JPY')
  expect(pendingBar.price_exponent_mode).toBe('legacy_100')
  expect(pendingBar.price_reentry_pending).toBe(true)

  await page.goto('/admin/payments')
  await expect(page.getByRole('heading', { name: 'Payments' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Payment settings' })).toBeVisible()
  const facts = page.locator('.payments-facts')
  await expect(facts).toContainText('Disabled')
  await expect(facts).toContainText('Not configured')
  await expect(facts).toContainText('JPY')
  await expect(facts).toContainText('Standard')
  await expect(facts).toContainText('Needed')
  await expect(
    page.getByText('Price re-entry is required before enabling payments.'),
  ).toBeVisible()
  await expect(page.getByLabel('Price for Sake')).toBeVisible()
  await screenshot(page, 'admin-payments-reentry-required.png')

  const edit = await context.request.patch(`/api/staff/menu/drinks/${sakeId}`, {
    data: { price_cents: 1300 },
  })
  expect(edit.status()).toBe(200)

  await page.getByLabel('Price for Sake').fill('500')
  await page.getByLabel('Price for Water').fill('0')
  await page.getByRole('button', { name: 'Save menu prices' }).click()
  await expect(page.getByRole('alert')).toContainText(
    'Menu changed while you were entering prices. Prices were reloaded — review and submit again to confirm.',
  )
  await screenshot(page, 'admin-payments-reentry-stale.png')

  await page.getByRole('button', { name: 'Save menu prices' }).click()
  await expect(page.getByRole('status')).toHaveText(
    'Prices saved. Your menu prices are now updated.',
  )
  await expect(facts).toContainText('Updated for payments')
  await expect(facts).toContainText('Done')
  const reenteredBar = await loadBar(page)
  expect(reenteredBar.price_exponent_mode).toBe('minor_units')
  expect(reenteredBar.price_reentry_pending).toBe(false)
  expect(reenteredBar.menu_version).toBeGreaterThan(pendingBar.menu_version)
  const drinks = (await (
    await context.request.get('/api/staff/menu/drinks')
  ).json()) as { drinks: Array<{ id: string; price_cents: number }> }
  expect(drinks.drinks.find((drink) => drink.id === sakeId)?.price_cents).toBe(500)
  expect(drinks.drinks.find((drink) => drink.name === 'Water')?.price_cents).toBe(0)
  await screenshot(page, 'admin-payments-reentry-saved.png')

  await page.getByRole('button', { name: 'Enable payments' }).click()
  await expect(page.getByRole('alert')).toHaveText('Payments provider is not configured')
  const afterEnable = await loadBar(page)
  expect(afterEnable.payments_enabled).toBe(false)
  expect(afterEnable.price_exponent_mode).toBe('minor_units')
  await screenshot(page, 'admin-payments-enable-error.png')
})

test('admin completes required KRW price re-entry with zero-decimal minor units', async ({
  context,
  page,
}) => {
  const id = uniqueId()
  await signupAdmin(context, id)
  const categoryResponse = await context.request.post('/api/staff/menu/categories', {
    data: { name: 'Drinks', sort_order: 0 },
  })
  const categoryId = ((await categoryResponse.json()) as { category: { id: string } }).category.id
  await addDrink(context, 'Soju', 1200, categoryId)

  await page.goto('/admin/settings')
  await page.getByLabel('Currency').fill('KRW')
  await page.getByRole('button', { name: 'Save settings' }).click()
  await expect(page.getByRole('status')).toHaveText('Settings saved.')

  await page.goto('/admin/payments')
  await expect(page.getByRole('heading', { name: 'Payments' })).toBeVisible()
  await page.getByLabel('Price for Soju').fill('5000')
  await page.getByRole('button', { name: 'Save menu prices' }).click()
  await expect(page.getByRole('status')).toHaveText(
    'Prices saved. Your menu prices are now updated.',
  )
  const bar = await loadBar(page)
  expect(bar.currency).toBe('KRW')
  expect(bar.price_exponent_mode).toBe('minor_units')
  expect(bar.price_reentry_pending).toBe(false)
  const drinks = (await (
    await context.request.get('/api/staff/menu/drinks')
  ).json()) as { drinks: Array<{ name: string; price_cents: number }> }
  expect(drinks.drinks.find((drink) => drink.name === 'Soju')?.price_cents).toBe(5000)
  await expect(page.locator('.payments-facts')).toContainText('KRW')
  await screenshot(page, 'admin-payments-krw-reentry.png')
})

test('admin payments page explains price display settings in plain language', async ({
  page,
}) => {
  const login = await page.request.post('/api/auth/login', {
    data: { email: 'demo@example.com', password: 'demo-password' },
  })
  expect(login.status()).toBe(200)

  await page.goto('/admin/payments')
  await expect(page.getByRole('heading', { name: 'Payments' })).toBeVisible()
  const facts = page.locator('.payments-facts')
  await expect(facts).toContainText('Price display')
  await expect(facts).toContainText('Standard')
  await expect(facts).toContainText('Price re-entry')
  await expect(facts).toContainText('Not needed')
  const body = page.locator('body')
  await expect(body).not.toContainText('Legacy (/100)')
  await expect(body).not.toContainText('Minor units')
  await expect(body).not.toContainText('exponent groups')
  await expect(page.locator('.reentry-intro')).toContainText('not needed for this bar')

  await page.getByRole('button', { name: 'Re-enter menu prices (optional)' }).click()
  const hint = page.locator('.reentry-hint')
  await expect(hint).toContainText('USD')
  await expect(hint).toContainText('for example 12.50')
  await expect(body).not.toContainText('integer minor units')
  await screenshot(page, 'admin-payments-plain-language.png')
})

test('admin lists, filters, resolves, and ignores payment reviews without leaking guest data', async ({
  page,
}) => {
  const login = await page.request.post('/api/auth/login', {
    data: { email: 'demo@example.com', password: 'demo-password' },
  })
  expect(login.status()).toBe(200)

  const patches: Array<{ id: string; body: Record<string, unknown> }> = []
  const reviews = new Map<string, Record<string, unknown>>([
    [
      'review-1',
      {
        id: 'review-1',
        order_id: 'order-1',
        payment_session_id: 'session-1',
        source: 'webhook',
        reason: 'metadata_mismatch',
        detail: 'metadata did not match the stored session',
        provider_event_id: 'evt-1',
        resolution_status: 'open',
        created_at: '2026-12-28T12:00:00Z',
        resolved_at: null,
        guest_name: 'Secret Guest',
        bar_id: 'other-bar',
      },
    ],
    [
      'review-2',
      {
        id: 'review-2',
        order_id: null,
        payment_session_id: 'session-2',
        source: 'expire',
        reason: 'expire_failure',
        detail: 'expire retry exhausted',
        provider_event_id: null,
        resolution_status: 'open',
        created_at: '2026-12-28T12:01:00Z',
        resolved_at: null,
      },
    ],
    [
      'review-3',
      {
        id: 'review-3',
        order_id: 'order-3',
        payment_session_id: null,
        source: 'reconcile',
        reason: 'provider_ambiguity',
        detail: 'provider unavailable during reconcile',
        provider_event_id: null,
        resolution_status: 'resolved',
        created_at: '2026-12-27T12:00:00Z',
        resolved_at: '2026-12-27T12:05:00Z',
      },
    ],
  ])

  await page.route('**/api/admin/payment-reviews**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.pathname === '/api/admin/payment-reviews' && request.method() === 'GET') {
      const status = url.searchParams.get('status')
      const listing = [...reviews.values()]
        .filter((review) => status === null || review.resolution_status === status)
        .sort((a, b) => String(b.created_at).localeCompare(String(a.created_at)))
      return fulfillJson(route, 200, { payment_reviews: listing })
    }
    if (url.pathname.startsWith('/api/admin/payment-reviews/') && request.method() === 'PATCH') {
      const id = decodeURIComponent(url.pathname.split('/').pop() ?? '')
      const review = reviews.get(id)
      if (!review) return fulfillJson(route, 404, { detail: 'Payment review not found' })
      const body = request.postDataJSON() as Record<string, unknown>
      patches.push({ id, body })
      const updated = {
        ...review,
        resolution_status: body.resolution_status,
        resolved_at: '2026-12-28T12:10:00Z',
      }
      reviews.set(id, updated)
      return fulfillJson(route, 200, updated)
    }
    return route.abort()
  })

  await page.goto('/admin')
  const paymentsLink = page
    .getByRole('navigation', { name: 'Admin sections' })
    .getByRole('link', { name: 'Payments' })
  await expect(paymentsLink).toHaveAttribute('href', '/admin/payments')
  await paymentsLink.click()
  await expect(page.getByRole('heading', { name: 'Payments' })).toBeVisible()

  const list = page.getByRole('list', { name: 'Payment reviews' })
  await expect(list.getByRole('listitem')).toHaveCount(2)
  await expect(list).toContainText('metadata_mismatch')
  await expect(list).toContainText('order-1')
  await expect(list).toContainText('session-1')
  await expect(list).toContainText('metadata did not match the stored session')
  await expect(page.locator('body')).not.toContainText('Secret Guest')
  await expect(page.locator('body')).not.toContainText('other-bar')
  await screenshot(page, 'admin-payments-reviews-open.png')

  const reviewOne = list.getByRole('listitem').filter({ hasText: 'metadata_mismatch' })
  await reviewOne.getByRole('button', { name: 'Resolve' }).click()
  await expect(list.getByRole('listitem')).toHaveCount(1)
  expect(patches[0]).toEqual({ id: 'review-1', body: { resolution_status: 'resolved' } })

  const reviewTwo = list.getByRole('listitem').filter({ hasText: 'expire_failure' })
  await reviewTwo.getByRole('button', { name: 'Ignore' }).click()
  await expect(page.getByText('No open payment reviews.')).toBeVisible()
  expect(patches[1]).toEqual({ id: 'review-2', body: { resolution_status: 'ignored' } })
  await screenshot(page, 'admin-payments-reviews-empty.png')

  await page.getByLabel('Review status').selectOption('resolved')
  await expect(list).toContainText('metadata_mismatch')
  await expect(list).toContainText('provider_ambiguity')
  await screenshot(page, 'admin-payments-reviews-resolved.png')

  await page.getByLabel('Review status').selectOption('ignored')
  await expect(list).toContainText('expire_failure')
  await expect(list).not.toContainText('metadata_mismatch')
  await screenshot(page, 'admin-payments-reviews-ignored.png')
})

test('admin sees a recoverable error for a cross-bar payment review update', async ({ page }) => {
  const login = await page.request.post('/api/auth/login', {
    data: { email: 'demo@example.com', password: 'demo-password' },
  })
  expect(login.status()).toBe(200)
  let listCalls = 0

  await page.route('**/api/admin/payment-reviews**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.pathname === '/api/admin/payment-reviews' && request.method() === 'GET') {
      listCalls += 1
      return fulfillJson(route, 200, {
        payment_reviews: [
          {
            id: 'other-bar-review',
            order_id: 'order-other',
            payment_session_id: 'session-other',
            source: 'webhook',
            reason: 'late_settlement',
            detail: 'late paid event',
            provider_event_id: 'evt-other',
            resolution_status: 'open',
            created_at: '2026-12-28T12:00:00Z',
            resolved_at: null,
          },
        ],
      })
    }
    if (url.pathname.startsWith('/api/admin/payment-reviews/') && request.method() === 'PATCH') {
      return fulfillJson(route, 404, { detail: 'Payment review not found' })
    }
    return route.abort()
  })

  await page.goto('/admin/payments')
  const list = page.getByRole('list', { name: 'Payment reviews' })
  await expect(list).toContainText('late_settlement')
  await list.getByRole('button', { name: 'Resolve' }).click()
  await expect(page.getByRole('alert')).toHaveText('Payment review not found')
  await expect(list).toContainText('late_settlement')
  await expect.poll(() => listCalls).toBeGreaterThanOrEqual(2)
  await screenshot(page, 'admin-payments-review-cross-bar-error.png')
})

test('admin can open and cancel an optional price re-entry form without changing the bar', async ({
  page,
}) => {
  const login = await page.request.post('/api/auth/login', {
    data: { email: 'demo@example.com', password: 'demo-password' },
  })
  expect(login.status()).toBe(200)

  const before = await loadBar(page)

  await page.goto('/admin')
  const paymentsLink = page
    .getByRole('navigation', { name: 'Admin sections' })
    .getByRole('link', { name: 'Payments' })
  await paymentsLink.click()
  await expect(page.getByRole('heading', { name: 'Payments' })).toBeVisible()
  const facts = page.locator('.payments-facts')
  await expect(facts).toContainText('Not needed')
  await expect(page.getByText(/not needed for this bar/i)).toBeVisible()

  const trigger = page.getByRole('button', { name: 'Re-enter menu prices (optional)' })
  await expect(trigger).toBeVisible()
  await trigger.click()
  await expect(page.locator('.reentry-form')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Save menu prices' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Cancel' })).toBeVisible()
  await screenshot(page, 'admin-payments-reentry-optional-open.png')

  await page.getByRole('button', { name: 'Save menu prices' }).click()
  await expect(page.getByRole('alert')).toContainText('Enter a valid price for')
  await page.getByRole('button', { name: 'Cancel' }).click()
  await expect(page.locator('.reentry-form')).toHaveCount(0)
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(trigger).toBeVisible()
  await screenshot(page, 'admin-payments-reentry-optional-cancelled.png')

  const after = await loadBar(page)
  expect(after.price_exponent_mode).toBe(before.price_exponent_mode)
  expect(after.price_reentry_pending).toBe(before.price_reentry_pending)
  expect(after.menu_version).toBe(before.menu_version)
})

test('staff walk-up order shows a checkout link and QR for an unpaid order', async ({
  page,
}) => {
  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  const checkoutUrl = 'stub://checkout/session-pay-1'
  const order = {
    id: 'order-pay-1',
    guest_name: 'Walk-up Pay Guest',
    status: 'pending',
    payment_status: 'unpaid',
    total_cents: 1500,
    currency: 'JPY',
    price_exponent_mode: 'minor_units',
    table_id: null,
    table_label: '4',
    payment_state: null as string | null,
    checkout_url: null as string | null,
    expires_at: null as string | null,
    note: '',
    created_at: '2026-12-28T12:00:00Z',
    updated_at: '2026-12-28T12:00:00Z',
    items: [
      {
        id: 'item-pay-1',
        drink_id: 'drink-sake',
        drink_name: 'Sake',
        unit_price_cents: 1500,
        quantity: 1,
        note: '',
      },
    ],
  }

  await page.route('**/api/staff/me', (route) =>
    fulfillJson(route, 200, {
      bar: {
        id: 'demo-bar',
        slug: 'demo-bar',
        name: 'The Home Bar',
        tagline: '',
        currency: 'JPY',
        payments_enabled: true,
        price_exponent_mode: 'minor_units',
      },
      role: 'bartender',
      label: 'Demo bartender',
    }),
  )
  await page.route('**/api/staff/orders**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.pathname === '/api/staff/orders' && request.method() === 'GET') {
      return fulfillJson(route, 200, { orders: [order] })
    }
    if (
      url.pathname === '/api/staff/orders/order-pay-1/checkout-session' &&
      request.method() === 'POST'
    ) {
      order.checkout_url = checkoutUrl
      order.expires_at = '2099-01-01T00:00:00Z'
      order.payment_state = 'open'
      return fulfillJson(route, 200, {
        payment_session_id: 'session-pay-1',
        provider: 'stub',
        checkout_url: checkoutUrl,
        expires_at: order.expires_at,
        amount_cents: 1500,
        currency: 'JPY',
      })
    }
    return route.abort()
  })

  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
  const card = page.getByRole('listitem').filter({ hasText: 'Walk-up Pay Guest' })
  await expect(card).toContainText('Payment: Unpaid')
  await expect(card).toContainText('Table 4')
  await expect(card.locator('.queue-total')).toHaveText('Total: ¥1,500')
  await card.getByRole('button', { name: 'Create checkout link' }).click()
  await expect(card.getByRole('link', { name: 'Open checkout link' })).toHaveAttribute(
    'href',
    checkoutUrl,
  )
  await expect(card.getByRole('img', { name: 'Checkout link QR code' })).toBeVisible()
  await expect(card).toContainText('Payment state: Open')
  await expect(card.getByRole('button', { name: 'Create checkout link' })).toHaveCount(0)
  await screenshot(page, 'staff-walkup-checkout-link.png')
})
