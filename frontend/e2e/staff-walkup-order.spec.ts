import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test.use({ viewport: { width: 768, height: 1024 } })
// These tests share the seeded demo bar's live queue; run them in one worker so orders
// created by one test do not show up in another test's queue assertions.
test.describe.configure({ mode: 'serial' })

test('staff creates a walk-up order from the queue UI', async ({ page }) => {
  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const guestName = `Walk-up ${suffix}`

  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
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

  await form.getByLabel('Guest name (optional)').fill(guestName)
  await form.getByLabel('Quantity for Margarita').fill('2')
  await form.getByLabel('Quantity for Sparkling Water').fill('1')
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

test('walk-up card stays addressable when a concurrent order is newer', async ({ page }) => {
  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const walkUpGuest = `Walk-up Concurrent ${suffix}`
  const concurrentGuest = `Concurrent Guest ${suffix}`
  const trackedGuests = new Set([walkUpGuest, concurrentGuest])

  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  try {
    await page.goto('/staff/queue')
    await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

    await page.getByRole('button', { name: 'New walk-up order' }).click()
    const form = page.getByRole('region', { name: 'New walk-up order' })
    await expect(form).toBeVisible()
    await form.getByLabel('Guest name (optional)').fill(walkUpGuest)
    await form.getByLabel('Quantity for Margarita').fill('1')
    await form.getByRole('button', { name: 'Submit order' }).click()
    await expect(form).toHaveCount(0)
    await expect(page.getByRole('status')).toHaveText(`Order added for ${walkUpGuest}`)

    const walkUpCard = page.locator('.queue-list .queue-card').filter({ hasText: walkUpGuest })
    await expect(walkUpCard).toBeVisible()
    await expect(walkUpCard.locator('.queue-status')).toHaveText('pending')
    await expect(walkUpCard.getByRole('button', { name: 'Accept' })).toBeVisible()

    const concurrentRes = await page.request.post('/api/bars/demo-bar/orders', {
      data: {
        guest_token: `walkup-concurrent-${suffix}`,
        guest_name: concurrentGuest,
        items: [{ drink_id: 'drink-negroni', quantity: 1 }],
      },
    })
    expect(concurrentRes.status()).toBe(201)

    const concurrentCard = page
      .locator('.queue-list .queue-card')
      .filter({ hasText: concurrentGuest })
    await expect(concurrentCard).toBeVisible({ timeout: 10000 })
    await expect(walkUpCard).toBeVisible()
    await expect(walkUpCard.locator('.queue-status')).toHaveText('pending')
    await expect(walkUpCard.getByRole('button', { name: 'Accept' })).toBeVisible()
    await screenshot(page, 'staff-walkup-concurrent-order.png')

    await walkUpCard.getByRole('button', { name: 'Accept' }).click()
    await expect(walkUpCard.locator('.queue-status')).toHaveText('accepted')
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
  }
})

test('walk-up confirmation banner clears once the created order is served or cancelled', async ({
  page,
}) => {
  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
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
  await expect(page.getByRole('status')).toHaveCount(0)
  await screenshot(page, 'staff-walkup-banner-cleared.png')

  const cancelledGuest = `Cancelled Guest ${suffix}`
  const cancelledCard = await createWalkUp(cancelledGuest)
  await cancelledCard
    .getByRole('button', { name: `Cancel order for ${cancelledGuest}` })
    .click()
  await expect(cancelledCard).toHaveCount(0)
  await expect(page.getByRole('status')).toHaveCount(0)
  await screenshot(page, 'staff-walkup-cancelled-banner-cleared.png')
})

test('walk-up confirmation banner clears when another device serves or cancels the order', async ({
  page,
  browser,
}, testInfo) => {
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
      data: { code: 'DEMO-2345-6789' },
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
    await expect(page.getByRole('status')).toHaveCount(0, { timeout: 10000 })
    await screenshot(page, 'staff-walkup-cross-device-served.png')

    const cancelledCardOnA = await createWalkUp(cancelledGuest)
    const cancelledCardOnB = secondPage
      .locator('.queue-list .queue-card')
      .filter({ hasText: cancelledGuest })
    await expect(cancelledCardOnB).toBeVisible({ timeout: 10000 })
    await cancelledCardOnB
      .getByRole('button', { name: `Cancel order for ${cancelledGuest}` })
      .click()
    await expect(cancelledCardOnB).toHaveCount(0)
    await expect(cancelledCardOnA).toHaveCount(0, { timeout: 10000 })
    await expect(page.getByRole('status')).toHaveCount(0, { timeout: 10000 })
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
  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  let allowLoad = false
  await page.route(
    (url) => url.pathname === '/api/bars/demo-bar',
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
  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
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
  await expect(page.getByRole('status')).toHaveCount(0)
  await expect(form).toBeVisible()
  await expect(form.getByLabel('Guest name (optional)')).toHaveValue('Retry Guest')
  await expect(form.getByLabel('Quantity for Negroni')).toHaveValue('1')
  await screenshot(page, 'staff-walkup-error.png')
})
