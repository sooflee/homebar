import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('staff sees table labels, filters by table, and closes a table session', async ({
  page,
  playwright,
}, testInfo) => {
  const baseURL =
    (testInfo.project.use.baseURL as string | undefined) ?? 'http://127.0.0.1:4173'
  const suffix = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
  const email = `table-staff-${suffix}@example.com`
  const slug = `table-staff-${suffix}`
  const adminContext = await playwright.request.newContext({ baseURL })

  try {
    const signup = await adminContext.post('/api/auth/signup', {
      data: {
        email,
        password: 'password123',
        bar_name: `Table Staff Bar ${suffix}`,
        slug,
      },
    })
    expect(signup.status()).toBe(201)

    const category = await adminContext.post('/api/staff/menu/categories', {
      data: { name: 'Cocktails', sort_order: 0 },
    })
    expect(category.status()).toBe(201)
    const categoryId = ((await category.json()) as { category: { id: string } }).category.id
    const drink = await adminContext.post('/api/staff/menu/drinks', {
      data: { name: 'Spritz', category_id: categoryId, price_cents: 1200 },
    })
    expect(drink.status()).toBe(201)
    const drinkId = ((await drink.json()) as { drink: { id: string } }).drink.id

    const tableResponse = await adminContext.post('/api/admin/tables', {
      data: { label: '7' },
    })
    expect(tableResponse.status()).toBe(201)
    const table = ((await tableResponse.json()) as {
      table: { id: string; label: string; qr_token: string }
    }).table

    const shiftCode = await adminContext.post('/api/admin/shift-codes', {
      data: { label: 'Table staff', role: 'server' },
    })
    expect(shiftCode.status()).toBe(201)
    const code = ((await shiftCode.json()) as { code: string }).code

    const guestToken = `table-staff-guest-${suffix}`
    const tableOrdersUrl = `/api/bars/_tables/${encodeURIComponent(table.qr_token)}/orders`
    const oldOrderResponse = await page.request.post(tableOrdersUrl, {
      data: {
        guest_token: guestToken,
        guest_name: `Table Guest ${suffix}`,
        items: [{ drink_id: drinkId, quantity: 1 }],
      },
    })
    expect(oldOrderResponse.status()).toBe(201)
    const oldOrder = (await oldOrderResponse.json()) as { id: string }

    const login = await page.request.post('/api/staff/session', { data: { code } })
    expect(login.status()).toBe(200)
    const walkupResponse = await page.request.post('/api/staff/orders', {
      data: {
        guest_name: `Walk-up Guest ${suffix}`,
        items: [{ drink_id: drinkId, quantity: 1 }],
      },
    })
    expect(walkupResponse.status()).toBe(201)

    await page.goto('/staff/queue')
    await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'Table sessions' })).toBeVisible()

    const tableCard = page
      .getByRole('listitem')
      .filter({ hasText: `Table Guest ${suffix}` })
      .last()
    await expect(tableCard).toBeVisible()
    await expect(tableCard.locator('.queue-card-header .queue-table')).toHaveText('Table 7')
    const walkupCard = page
      .getByRole('listitem')
      .filter({ hasText: `Walk-up Guest ${suffix}` })
      .last()
    await expect(walkupCard).toBeVisible()
    await screenshot(page, 'table-staff-queue.png')

    const filter = page.getByLabel('Filter by table')
    await filter.selectOption(table.id)
    await expect(tableCard).toBeVisible()
    await expect(walkupCard).toHaveCount(0)
    await screenshot(page, 'table-staff-filtered-table.png')

    await filter.selectOption('unassigned')
    await expect(walkupCard).toBeVisible()
    await expect(tableCard).toHaveCount(0)
    await screenshot(page, 'table-staff-filtered-walkup.png')

    await filter.selectOption('all')

    page.once('dialog', (dialog) => void dialog.accept())
    await page.getByRole('button', { name: 'Close table 7 session' }).click()
    await expect(page.getByRole('alert')).toHaveText('Table has active orders')
    await expect(tableCard).toBeVisible()
    await screenshot(page, 'table-staff-close-blocked.png')

    await tableCard
      .getByRole('button', { name: `Accept order for Table Guest ${suffix}` })
      .click()
    await expect(tableCard.locator('.queue-status')).toHaveText('accepted')
    await tableCard
      .getByRole('button', { name: `Start preparing order for Table Guest ${suffix}` })
      .click()
    await tableCard
      .getByRole('button', { name: `Mark ready order for Table Guest ${suffix}` })
      .click()
    await tableCard
      .getByRole('button', { name: `Mark served order for Table Guest ${suffix}` })
      .click()
    await expect(
      page.getByRole('listitem').filter({ hasText: `Table Guest ${suffix}` }),
    ).toHaveCount(0)

    page.once('dialog', (dialog) => {
      expect(dialog.message()).toBe('Close table 7 session? Guests will start a new visit.')
      void dialog.accept()
    })
    await page.getByRole('button', { name: 'Close table 7 session' }).click()
    await expect(page.getByRole('status')).toHaveText(
      'Table 7 session closed — next visit starts fresh',
    )
    await screenshot(page, 'table-staff-session-closed.png')

    const oldVisit = await page.request.get(tableOrdersUrl, {
      params: { guest_token: guestToken },
    })
    expect(oldVisit.status()).toBe(200)
    expect(((await oldVisit.json()) as { orders: unknown[] }).orders).toEqual([])

    const newOrderResponse = await page.request.post(tableOrdersUrl, {
      data: {
        guest_token: guestToken,
        guest_name: `New Visit ${suffix}`,
        items: [{ drink_id: drinkId, quantity: 2 }],
      },
    })
    expect(newOrderResponse.status()).toBe(201)
    const newOrder = (await newOrderResponse.json()) as { id: string }
    const newVisit = await page.request.get(tableOrdersUrl, {
      params: { guest_token: guestToken },
    })
    expect(newVisit.status()).toBe(200)
    const newVisitIds = (
      (await newVisit.json()) as { orders: Array<{ id: string }> }
    ).orders.map((order) => order.id)
    expect(newVisitIds).toEqual([newOrder.id])

    const history = await page.request.get('/api/staff/orders', {
      params: { status: 'all' },
    })
    expect(history.status()).toBe(200)
    const historyOrders = (
      (await history.json()) as { orders: Array<{ id: string; table_label: string | null }> }
    ).orders
    expect(
      historyOrders.some(
        (order) => order.id === oldOrder.id && order.table_label === '7',
      ),
    ).toBe(true)
  } finally {
    await adminContext.dispose()
  }
})

test('inactive table shows Inactive status and disabled Close session', async ({ page }) => {
  await page.setViewportSize({ width: 768, height: 1024 })

  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  await page.goto('/staff/queue')
  const sessions = page.getByRole('region', { name: 'Table sessions' })
  await expect(sessions).toBeVisible()

  const inactiveRow = sessions.getByRole('listitem').filter({ hasText: 'Table 12' })
  await expect(inactiveRow.locator('.table-session-status')).toHaveText('Inactive')
  await expect(
    inactiveRow.getByRole('button', { name: 'Close table 12 session' }),
  ).toBeDisabled()

  const activeRow = sessions.getByRole('listitem').filter({ hasText: 'Table 4' })
  await expect(activeRow.locator('.table-session-status')).toHaveText('Active')
  await expect(
    activeRow.getByRole('button', { name: 'Close table 4 session' }),
  ).toBeEnabled()

  await screenshot(page, 'table-staff-inactive-session.png')
})
