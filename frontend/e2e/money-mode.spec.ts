import { expect, test, type BrowserContext, type Page, type Route } from '@playwright/test'

import { screenshot } from './helpers'

async function fulfillJson(route: Route, status: number, body: unknown): Promise<void> {
  await route.fulfill({
    status,
    contentType: 'application/json',
    body: JSON.stringify(body),
  })
}

async function signInAsDemoAdmin(context: BrowserContext): Promise<void> {
  const response = await context.request.post('/api/auth/login', {
    data: { email: 'demo@example.com', password: 'demo-password' },
  })
  expect(response.status()).toBe(200)
}

async function signInAsDemoStaff(context: BrowserContext): Promise<void> {
  const response = await context.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(response.status()).toBe(200)
}

async function expectNoHorizontalOverflow(page: Page): Promise<void> {
  const overflows = await page.evaluate(
    () => document.documentElement.scrollWidth > window.innerWidth,
  )
  expect(overflows).toBe(false)
}

function yenMenuPayload(currency = 'JPY') {
  return {
    bar: {
      slug: 'yen-bar',
      name: 'Yen Bar',
      tagline: 'Small plates, big yen',
      currency,
      payments_enabled: false,
      price_exponent_mode: 'minor_units',
    },
    categories: [{ id: 'cat-drinks', name: 'Drinks', sort_order: 0 }],
    drinks: [
      {
        id: 'drink-sake',
        category_id: 'cat-drinks',
        name: 'Sake',
        description: 'House sake',
        price_cents: 500,
        image_url: null,
        is_available: true,
        sort_order: 0,
      },
      {
        id: 'drink-water',
        category_id: 'cat-drinks',
        name: 'Water',
        description: '',
        price_cents: 0,
        image_url: null,
        is_available: true,
        sort_order: 1,
      },
    ],
  }
}

test('guest sees JPY minor_units menu, cart, confirmation, and order snapshots', async ({
  page,
}) => {
  const historicalOrder = {
    id: 'order-historical',
    guest_name: 'Old Guest',
    status: 'served',
    payment_status: 'not_required',
    total_cents: 1200,
    currency: 'USD',
    price_exponent_mode: 'legacy_100',
    note: '',
    created_at: '2026-12-20T22:50:00Z',
    updated_at: '2026-12-20T23:05:00Z',
    items: [
      {
        id: 'item-historical',
        drink_id: 'drink-negroni',
        drink_name: 'Negroni',
        unit_price_cents: 1200,
        quantity: 1,
        note: '',
      },
    ],
    status_history: [],
  }
  const currentOrder = {
    id: 'order-current',
    guest_name: 'Yen Guest',
    status: 'served',
    payment_status: 'not_required',
    total_cents: 500,
    currency: 'JPY',
    price_exponent_mode: 'minor_units',
    note: '',
    created_at: '2026-12-21T00:15:00Z',
    updated_at: '2026-12-21T00:20:00Z',
    items: [
      {
        id: 'item-current',
        drink_id: 'drink-sake',
        drink_name: 'Sake',
        unit_price_cents: 500,
        quantity: 1,
        note: '',
      },
    ],
    status_history: [],
  }

  await page.route('**/api/bars/funnel-events', (route) =>
    fulfillJson(route, 202, {}),
  )
  await page.route('**/api/bars/yen-bar**', async (route) => {
    const request = route.request()
    const path = new URL(request.url()).pathname
    if (path === '/api/bars/yen-bar') {
      return fulfillJson(route, 200, yenMenuPayload())
    }
    if (path === '/api/bars/yen-bar/orders' && request.method() === 'POST') {
      return fulfillJson(route, 201, {
        id: 'order-new',
        guest_name: '',
        status: 'pending',
        payment_status: 'not_required',
        total_cents: 500,
        currency: 'JPY',
        price_exponent_mode: 'minor_units',
        note: '',
        items: [{ drink_name: 'Sake', quantity: 1, note: '' }],
      })
    }
    if (path === '/api/bars/yen-bar/orders' && request.method() === 'GET') {
      return fulfillJson(route, 200, { orders: [historicalOrder, currentOrder] })
    }
    return route.abort()
  })

  await page.goto('/b/yen-bar')
  await expect(page.getByRole('heading', { name: 'Yen Bar' })).toBeVisible()
  const sake = page.getByRole('listitem').filter({ hasText: 'Sake' })
  await expect(sake).toContainText('¥500')
  const water = page.getByRole('listitem').filter({ hasText: 'Water' })
  await expect(water).toContainText('Free')
  await expectNoHorizontalOverflow(page)
  await screenshot(page, 'guest-yen-menu.png')

  await page.getByRole('button', { name: 'Add Sake' }).click()
  await page.getByRole('button', { name: 'Cart (1)' }).click()
  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toContainText('¥500')
  await expect(dialog.getByRole('button', { name: /pay/i })).toHaveCount(0)
  await screenshot(page, 'guest-yen-cart.png')

  await dialog.getByRole('button', { name: 'Place order' }).click()
  const confirmation = page.getByRole('status', { name: 'Order confirmation' })
  await expect(confirmation).toContainText('Total: ¥500')
  await screenshot(page, 'guest-yen-confirmation.png')

  await page.goto('/b/yen-bar/orders')
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  const oldCard = page.locator('.order-card').filter({ hasText: 'Old Guest' })
  await expect(oldCard).toContainText('$12.00')
  const yenCard = page.locator('.order-card').filter({ hasText: 'Yen Guest' })
  await expect(yenCard).toContainText('¥500')
  await screenshot(page, 'guest-yen-orders.png')
})

test('staff queue and walk-up form render JPY minor_units and order snapshots', async ({
  context,
  page,
}) => {
  await signInAsDemoStaff(context)
  const yenOrder = {
    id: 'order-yen',
    guest_name: 'Yen Guest',
    status: 'pending',
    payment_status: 'not_required',
    total_cents: 500,
    currency: 'JPY',
    price_exponent_mode: 'minor_units',
    note: '',
    created_at: '2026-12-21T10:00:00Z',
    updated_at: '2026-12-21T10:00:00Z',
    items: [
      {
        id: 'item-yen',
        drink_id: 'drink-sake',
        drink_name: 'Sake',
        unit_price_cents: 500,
        quantity: 1,
        note: '',
      },
    ],
  }
  const legacyOrder = {
    ...yenOrder,
    id: 'order-legacy',
    guest_name: 'Legacy Guest',
    total_cents: 1200,
    currency: 'USD',
    price_exponent_mode: 'legacy_100',
    items: [
      {
        id: 'item-legacy',
        drink_id: 'drink-negroni',
        drink_name: 'Negroni',
        unit_price_cents: 1200,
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
        name: 'Yen Bar',
        tagline: '',
        currency: 'JPY',
        payments_enabled: false,
        price_exponent_mode: 'minor_units',
      },
      role: 'bartender',
      label: 'Demo bartender',
    }),
  )
  await page.route('**/api/staff/orders**', (route) =>
    fulfillJson(route, 200, { orders: [yenOrder, legacyOrder] }),
  )
  await page.route('**/api/bars/demo-bar', (route) =>
    fulfillJson(route, 200, yenMenuPayload()),
  )

  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
  const yenCard = page.locator('.queue-card').filter({ hasText: 'Yen Guest' })
  await expect(yenCard.locator('.queue-total')).toHaveText('Total: ¥500')
  const legacyCard = page.locator('.queue-card').filter({ hasText: 'Legacy Guest' })
  await expect(legacyCard.locator('.queue-total')).toHaveText('Total: $12.00')
  await expectNoHorizontalOverflow(page)
  await screenshot(page, 'staff-yen-queue.png')

  await page.getByRole('button', { name: 'New walk-up order' }).click()
  const walkup = page.getByRole('region', { name: 'New walk-up order' })
  await expect(walkup.getByText('Sake', { exact: true })).toBeVisible()
  await expect(walkup).toContainText('¥500')
  await expect(walkup.locator('.walkup-total')).toHaveText('Total: ¥0')
  await walkup.getByLabel('Quantity for Sake').fill('2')
  await expect(walkup.locator('.walkup-total')).toHaveText('Total: ¥1,000')
  await screenshot(page, 'staff-yen-walkup.png')
})

test('admin order history renders order snapshots for JPY minor_units', async ({
  context,
  page,
}) => {
  await signInAsDemoAdmin(context)
  const legacyOrder = {
    id: 'order-history-legacy',
    guest_name: 'Legacy Guest',
    status: 'served',
    payment_status: 'not_required',
    total_cents: 1200,
    currency: 'USD',
    price_exponent_mode: 'legacy_100',
    note: '',
    created_at: '2026-12-21T00:10:00Z',
    updated_at: '2026-12-21T00:12:00Z',
    items: [
      {
        id: 'item-history-legacy',
        drink_id: 'drink-negroni',
        drink_name: 'Negroni',
        unit_price_cents: 1200,
        quantity: 1,
        note: '',
      },
    ],
  }
  const yenOrder = {
    id: 'order-history-yen',
    guest_name: 'Yen Guest',
    status: 'pending',
    payment_status: 'not_required',
    total_cents: 500,
    currency: 'JPY',
    price_exponent_mode: 'minor_units',
    note: '',
    created_at: '2026-12-21T00:15:00Z',
    updated_at: '2026-12-21T00:15:00Z',
    items: [
      {
        id: 'item-history-yen',
        drink_id: 'drink-sake',
        drink_name: 'Sake',
        unit_price_cents: 500,
        quantity: 1,
        note: '',
      },
    ],
  }

  await page.route('**/api/admin/bar**', (route) =>
    fulfillJson(route, 200, {
      id: 'demo-bar',
      slug: 'demo-bar',
      name: 'Yen Bar',
      tagline: '',
      currency: 'JPY',
      price_exponent_mode: 'minor_units',
      payments_enabled: false,
      payments_configured: false,
    }),
  )
  await page.route('**/api/admin/orders**', (route) =>
    fulfillJson(route, 200, {
      orders: [yenOrder, legacyOrder],
      total: 2,
      limit: 20,
      offset: 0,
    }),
  )

  await page.goto('/admin/orders')
  await expect(page.getByRole('heading', { name: 'Order history' })).toBeVisible()
  const yenRow = page.locator('.order-row').filter({ hasText: 'Yen Guest' })
  await expect(yenRow.locator('.order-total')).toHaveText('¥500')
  const legacyRow = page.locator('.order-row').filter({ hasText: 'Legacy Guest' })
  await expect(legacyRow.locator('.order-total')).toHaveText('$12.00')
  await yenRow.locator('summary').click()
  await expect(yenRow.locator('.item-total')).toHaveText('¥500')
  await expectNoHorizontalOverflow(page)
  await screenshot(page, 'admin-yen-orders.png')
})

async function mockStaffMenu(
  page: Page,
  bar: { name: string; currency: string; price_exponent_mode: string },
  initialDrinks: Array<Record<string, unknown>>,
) {
  let drinks = initialDrinks
  const writes: Array<{ method: string; url: string; body: Record<string, unknown> }> = []

  await page.route('**/api/staff/me', (route) =>
    fulfillJson(route, 200, { bar, role: 'bartender', label: 'Demo bartender' }),
  )
  await page.route('**/api/staff/menu/categories', (route) =>
    fulfillJson(route, 200, {
      categories: [{ id: 'cat-drinks', name: 'Drinks', sort_order: 0 }],
    }),
  )
  await page.route('**/api/staff/menu/drinks**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const method = request.method()
    if (method === 'GET' && url.pathname === '/api/staff/menu/drinks') {
      return fulfillJson(route, 200, { drinks })
    }
    if (method === 'POST' && url.pathname === '/api/staff/menu/drinks') {
      const body = request.postDataJSON() as Record<string, unknown>
      writes.push({ method, url: url.pathname, body })
      const created = { id: 'drink-created', ...body }
      drinks = [...drinks, created]
      return fulfillJson(route, 201, { drink: created })
    }
    if (method === 'PATCH' && url.pathname.startsWith('/api/staff/menu/drinks/')) {
      const id = url.pathname.split('/').pop()
      const body = request.postDataJSON() as Record<string, unknown>
      writes.push({ method, url: url.pathname, body })
      drinks = drinks.map((drink) => (drink.id === id ? { ...drink, ...body } : drink))
      return fulfillJson(route, 200, { drink: drinks.find((drink) => drink.id === id) })
    }
    return route.abort()
  })
  return writes
}

test('menu manager edits and creates JPY minor_units prices', async ({ context, page }) => {
  await signInAsDemoStaff(context)
  const writes = await mockStaffMenu(
    page,
    { name: 'Yen Bar', currency: 'JPY', price_exponent_mode: 'minor_units' },
    [
      {
        id: 'drink-sake',
        category_id: 'cat-drinks',
        name: 'Sake',
        description: '',
        price_cents: 500,
        image_url: null,
        is_available: true,
        sort_order: 0,
      },
    ],
  )

  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  const drinksSection = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: 'Menu items' }) })
  const sakeRow = drinksSection.getByRole('listitem').filter({ hasText: 'Sake' })
  await expect(sakeRow).toContainText('¥500')

  await drinksSection.getByRole('button', { name: 'Edit item Sake' }).click()
  const priceInput = drinksSection.getByLabel('Price')
  await expect(priceInput).toHaveValue('500')
  await expect(priceInput).toHaveAttribute('step', '1')
  await priceInput.fill('650')
  await drinksSection.getByRole('button', { name: 'Save item' }).click()
  await expect(sakeRow).toContainText('¥650')
  expect(writes.find((write) => write.method === 'PATCH')?.body.price_cents).toBe(650)

  await drinksSection.getByLabel('Item name').fill('Tea')
  await drinksSection.getByLabel('Price').fill('500')
  await drinksSection.getByRole('button', { name: 'Add item' }).click()
  const teaRow = drinksSection.getByRole('listitem').filter({ hasText: 'Tea' })
  await expect(teaRow).toContainText('¥500')
  expect(writes.find((write) => write.method === 'POST')?.body.price_cents).toBe(500)
  await expectNoHorizontalOverflow(page)
  await screenshot(page, 'menu-manager-yen.png')
})

test('menu manager creates KRW minor_units prices', async ({ context, page }) => {
  await signInAsDemoStaff(context)
  const writes = await mockStaffMenu(
    page,
    { name: 'Won Bar', currency: 'KRW', price_exponent_mode: 'minor_units' },
    [],
  )

  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  const drinksSection = page
    .locator('section')
    .filter({ has: page.getByRole('heading', { name: 'Menu items' }) })
  await drinksSection.getByLabel('Item name').fill('Soju')
  const priceInput = drinksSection.getByLabel('Price')
  await expect(priceInput).toHaveAttribute('step', '1')
  await priceInput.fill('500')
  await drinksSection.getByRole('button', { name: 'Add item' }).click()

  const sojuRow = drinksSection.getByRole('listitem').filter({ hasText: 'Soju' })
  await expect(sojuRow).toContainText('₩500')
  expect(writes.find((write) => write.method === 'POST')?.body.price_cents).toBe(500)
  await screenshot(page, 'menu-manager-krw.png')
})
