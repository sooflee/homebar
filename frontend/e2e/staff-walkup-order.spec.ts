import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

import { screenshot } from './helpers'

async function createIsolatedBar(page: Page, prefix: string) {
  const suffix = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 7)}`
  const email = `${prefix}-${suffix}@example.com`
  const slug = `${prefix}-${suffix}`
  const signup = await page.request.post('/api/auth/signup', {
    data: { email, password: 'password123', bar_name: `Walk-up ${suffix}`, slug },
  })
  expect(signup.status()).toBe(201)
  const category = await page.request.post('/api/staff/menu/categories', {
    data: { name: 'Classics', sort_order: 0 },
  })
  expect(category.status()).toBe(201)
  const categoryId = ((await category.json()) as { category: { id: string } }).category.id
  for (const [name, priceCents] of [
    ['Margarita', 1100],
    ['Sparkling Water', 0],
    ['Negroni', 1200],
  ] as const) {
    const drink = await page.request.post('/api/staff/menu/drinks', {
      data: { name, category_id: categoryId, price_cents: priceCents },
    })
    expect(drink.status()).toBe(201)
  }
  const shiftCode = await page.request.post('/api/admin/shift-codes', {
    data: { label: 'Walk-up staff', role: 'server' },
  })
  expect(shiftCode.status()).toBe(201)
  const code = ((await shiftCode.json()) as { code: string }).code
  return { slug, code }
}

test.use({ viewport: { width: 768, height: 1024 } })
// These tests share the seeded demo bar's live queue; run them in one worker so orders
// created by one test do not show up in another test's queue assertions.
test.describe.configure({ mode: 'serial' })

test('staff creates a walk-up order from the queue UI', async ({ page }) => {
  const bar = await createIsolatedBar(page, 'walkup-create')
  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const guestName = `Walk-up ${suffix}`

  const login = await page.request.post('/api/staff/session', {
    data: { code: bar.code },
  })
  expect(login.status()).toBe(200)

  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

  const toggle = page.getByRole('button', { name: 'New walk-up order' })
  await expect(toggle).toHaveAttribute('aria-expanded', 'false')
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')

  const form = page.getByRole('region', { name: 'New walk-up order' })
  await expect(form).toBeVisible()
  await expect(form.getByRole('heading', { name: 'New walk-up order' })).toBeVisible()

  await expect(form.getByText('Margarita', { exact: true })).toBeVisible()
  await expect(form.getByText('House Lager', { exact: true })).toHaveCount(0)

  await expect(form.locator('.walkup-total')).toHaveText('Total: $0.00')
  await expect(form.getByRole('button', { name: 'Submit order' })).toBeDisabled()
  await screenshot(page, 'staff-walkup-empty-total.png')

  await form.getByLabel('Quantity for Sparkling Water').fill('1')
  await expect(form.locator('.walkup-total')).toHaveText('Total: Free')

  await form.getByLabel('Guest name (optional)').fill(guestName)
  await form.getByLabel('Quantity for Margarita').fill('2')
  await form.getByLabel('Order note (optional)').fill('Table 3 — no ice')
  await form.getByLabel('Note for Margarita (optional)').fill('No ice, extra lime')
  await expect(form).toContainText('$22.00')
  await screenshot(page, 'staff-walkup-form.png')

  await form.getByRole('button', { name: 'Submit order' }).click()

  await expect(form).toHaveCount(0)
  await expect(page.getByRole('status')).toHaveText(`Order added for ${guestName}`)
  const card = page.locator('.queue-list .queue-card').filter({ hasText: guestName })
  await expect(card).toBeVisible()
  await expect(card).toHaveClass(/queue-card-new/)
  await expect(card).toHaveAttribute('data-new', 'true')
  await expect(card.locator('h2')).toBeFocused()
  await expect(card).toBeInViewport()
  await screenshot(page, 'staff-walkup-confirmed.png')
  await expect(card).toContainText('2 × Margarita')
  await expect(card).toContainText('1 × Sparkling Water')
  await expect(card.locator('.queue-note')).toHaveText('Note: Table 3 — no ice')
  const margaritaItem = card.locator('.queue-item').filter({ hasText: '2 × Margarita' })
  await expect(margaritaItem.locator('.queue-item-note')).toHaveText('Note: No ice, extra lime')
  await expect(card.locator('.queue-item .queue-note')).toHaveCount(0)
  await expect(card.locator('.queue-status')).toHaveText('pending')
  await expect(card.getByRole('button', { name: 'Accept' })).toBeVisible()
  await screenshot(page, 'staff-walkup-queued.png')

  const ordersRes = await page.request.get('/api/staff/orders')
  expect(ordersRes.status()).toBe(200)
  const { orders } = (await ordersRes.json()) as {
    orders: Array<{
      guest_name: string
      note: string
      items: Array<{ drink_name: string; note: string }>
    }>
  }
  const createdOrder = orders.find((order) => order.guest_name === guestName)
  expect(createdOrder).toBeTruthy()
  expect(createdOrder?.note).toBe('Table 3 — no ice')
  const margarita = createdOrder?.items.find((item) => item.drink_name === 'Margarita')
  const sparkling = createdOrder?.items.find((item) => item.drink_name === 'Sparkling Water')
  expect(margarita?.note).toBe('No ice, extra lime')
  expect(sparkling?.note).toBe('')

  await card.getByRole('button', { name: 'Accept' }).click()
  await expect(card.locator('.queue-status')).toHaveText('accepted')
})

test('walk-up confirmation banner clears once the created order is served or cancelled', async ({
  page,
}) => {
  const bar = await createIsolatedBar(page, 'walkup-banner')
  const login = await page.request.post('/api/staff/session', {
    data: { code: bar.code },
  })
  expect(login.status()).toBe(200)

  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

  async function createWalkUp(guestName: string) {
    const toggle = page.getByRole('button', { name: 'New walk-up order' })
    await toggle.click()
    const form = page.getByRole('region', { name: 'New walk-up order' })
    await form.getByLabel('Guest name (optional)').fill(guestName)
    await form.getByLabel('Quantity for Margarita').fill('1')
    await form.getByRole('button', { name: 'Submit order' }).click()
    await expect(form).toHaveCount(0)
    await expect(page.getByRole('status')).toHaveText(`Order added for ${guestName}`)
    const card = page.locator('.queue-list .queue-card').filter({ hasText: guestName })
    await expect(card).toBeVisible()
    return card
  }

  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const servedGuest = `Banner Guest ${suffix}`
  const servedCard = await createWalkUp(servedGuest)
  for (const [button, status] of [
    ['Accept', 'accepted'],
    ['Start preparing', 'preparing'],
    ['Mark ready', 'ready'],
    ['Mark served', 'served'],
  ] as const) {
    await servedCard
      .getByRole('button', { name: `${button} order for ${servedGuest}` })
      .click()
    if (button === 'Mark served') {
      await expect(servedCard).toHaveCount(0)
    } else {
      await expect(servedCard.locator('.queue-status')).toHaveText(status)
    }
  }
  await expect(page.getByRole('status')).toHaveText('')
  await screenshot(page, 'staff-walkup-banner-cleared.png')

  const cancelledGuest = `Cancelled Guest ${suffix}`
  const cancelledCard = await createWalkUp(cancelledGuest)
  page.once('dialog', (dialog) => {
    expect(dialog.message()).toBe(`Cancel order for ${cancelledGuest}?`)
    void dialog.accept()
  })
  await cancelledCard
    .getByRole('button', { name: `Cancel order for ${cancelledGuest}` })
    .click()
  await expect(cancelledCard).toHaveCount(0)
  await expect(page.getByRole('status')).toHaveText('')
  await screenshot(page, 'staff-walkup-cancelled-banner-cleared.png')
})

test('walk-up confirmation banner clears when another device serves or cancels the order', async ({
  page,
  browser,
}, testInfo) => {
  const bar = await createIsolatedBar(page, 'walkup-cross')
  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const servedGuest = `Cross Device Guest ${suffix}`
  const cancelledGuest = `Cross Device Cancel ${suffix}`
  const trackedGuests = new Set([servedGuest, cancelledGuest])
  const baseURL =
    (testInfo.project.use.baseURL as string | undefined) || 'http://127.0.0.1:4173'
  const secondContext = await browser.newContext({
    baseURL,
    viewport: { width: 390, height: 844 },
  })
  const secondPage = await secondContext.newPage()

  async function login(target: typeof page) {
    const loginRes = await target.request.post('/api/staff/session', {
      data: { code: bar.code },
    })
    expect(loginRes.status()).toBe(200)
  }

  async function createWalkUp(guestName: string) {
    await page.getByRole('button', { name: 'New walk-up order' }).click()
    const form = page.getByRole('region', { name: 'New walk-up order' })
    await form.getByLabel('Guest name (optional)').fill(guestName)
    await form.getByLabel('Quantity for Margarita').fill('1')
    await form.getByRole('button', { name: 'Submit order' }).click()
    await expect(form).toHaveCount(0)
    await expect(page.getByRole('status')).toHaveText(`Order added for ${guestName}`)
    const card = page.locator('.queue-list .queue-card').filter({ hasText: guestName })
    await expect(card).toBeVisible()
    await expect(card).toHaveClass(/queue-card-new/)
    await expect(card).toHaveAttribute('data-new', 'true')
    return card
  }

  try {
    await login(page)
    await login(secondPage)

    await page.goto('/staff/queue')
    await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
    await secondPage.goto('/staff/queue')
    await expect(secondPage.getByRole('heading', { name: 'Order queue' })).toBeVisible()

    const servedCardOnA = await createWalkUp(servedGuest)
    await screenshot(page, 'staff-walkup-cross-device-confirmed.png')

    const servedCardOnB = secondPage
      .locator('.queue-list .queue-card')
      .filter({ hasText: servedGuest })
    await expect(servedCardOnB).toBeVisible({ timeout: 10000 })
    for (const [button, status] of [
      ['Accept', 'accepted'],
      ['Start preparing', 'preparing'],
      ['Mark ready', 'ready'],
      ['Mark served', 'served'],
    ] as const) {
      await servedCardOnB
        .getByRole('button', { name: `${button} order for ${servedGuest}` })
        .click()
      if (button === 'Mark served') {
        await expect(servedCardOnB).toHaveCount(0)
      } else {
        await expect(servedCardOnB.locator('.queue-status')).toHaveText(status)
      }
    }
    await expect(servedCardOnA).toHaveCount(0, { timeout: 10000 })
    await expect(page.getByRole('status')).toHaveText('', { timeout: 10000 })
    await screenshot(page, 'staff-walkup-cross-device-served.png')

    const cancelledCardOnA = await createWalkUp(cancelledGuest)
    const cancelledCardOnB = secondPage
      .locator('.queue-list .queue-card')
      .filter({ hasText: cancelledGuest })
    await expect(cancelledCardOnB).toBeVisible({ timeout: 10000 })
    secondPage.once('dialog', (dialog) => {
      expect(dialog.message()).toBe(`Cancel order for ${cancelledGuest}?`)
      void dialog.accept()
    })
    await cancelledCardOnB
      .getByRole('button', { name: `Cancel order for ${cancelledGuest}` })
      .click()
    await expect(cancelledCardOnB).toHaveCount(0)
    await expect(cancelledCardOnA).toHaveCount(0, { timeout: 10000 })
    await expect(page.getByRole('status')).toHaveText('', { timeout: 10000 })
    await screenshot(page, 'staff-walkup-cross-device-cancelled.png')
  } finally {
    try {
      const ordersRes = await page.request.get('/api/staff/orders')
      if (ordersRes.ok()) {
        const { orders } = (await ordersRes.json()) as {
          orders: Array<{ id: string; guest_name: string }>
        }
        for (const order of orders) {
          if (!trackedGuests.has(order.guest_name)) continue
          await page.request.patch(`/api/staff/orders/${order.id}`, {
            data: { status: 'cancelled' },
          })
        }
      }
    } catch {
      // Best-effort cleanup of test orders.
    }
    await secondContext.close()
  }
})

test('staff recovers from a walk-up menu load error with Retry', async ({ page }) => {
  const bar = await createIsolatedBar(page, 'walkup-menu')
  const login = await page.request.post('/api/staff/session', {
    data: { code: bar.code },
  })
  expect(login.status()).toBe(200)

  let allowLoad = false
  await page.route(
    (url) => url.pathname === `/api/bars/${bar.slug}`,
    async (route) => {
      if (!allowLoad) {
        await route.fulfill({
          status: 500,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'Server error' }),
        })
        return
      }
      await route.continue()
    },
  )

  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
  await page.getByRole('button', { name: 'New walk-up order' }).click()

  const form = page.getByRole('region', { name: 'New walk-up order' })
  await expect(form.getByRole('heading', { name: 'New walk-up order' })).toBeVisible()
  await expect(form.getByRole('alert')).toHaveText('Could not load menu')
  const retry = form.getByRole('button', { name: 'Retry' })
  await expect(retry).toBeVisible()
  await screenshot(page, 'staff-walkup-menu-error.png')

  allowLoad = true
  await retry.click()
  await expect(form.getByText('Margarita', { exact: true })).toBeVisible()
  await expect(form.getByRole('button', { name: 'Submit order' })).toBeVisible()
  await screenshot(page, 'staff-walkup-menu-recovered.png')
})

test('staff sees an inline error when order creation fails', async ({ page }) => {
  const bar = await createIsolatedBar(page, 'walkup-error')
  const login = await page.request.post('/api/staff/session', {
    data: { code: bar.code },
  })
  expect(login.status()).toBe(200)

  await page.route('**/api/staff/orders', async (route) => {
    if (route.request().method() !== 'POST') {
      await route.continue()
      return
    }
    await route.fulfill({
      status: 409,
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'Drink is not available' }),
    })
  })

  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
  await page.getByRole('button', { name: 'New walk-up order' }).click()

  const form = page.getByRole('region', { name: 'New walk-up order' })
  await expect(form.getByText('Negroni', { exact: true })).toBeVisible()
  await form.getByLabel('Guest name (optional)').fill('Retry Guest')
  await form.getByLabel('Quantity for Negroni').fill('1')
  await form.getByRole('button', { name: 'Submit order' }).click()

  await expect(form.getByRole('alert')).toHaveText('Drink is not available')
  await expect(page.getByRole('status')).toHaveText('')
  await expect(form).toBeVisible()
  await expect(form.getByLabel('Guest name (optional)')).toHaveValue('Retry Guest')
  await expect(form.getByLabel('Quantity for Negroni')).toHaveValue('1')
  await screenshot(page, 'staff-walkup-error.png')
})
