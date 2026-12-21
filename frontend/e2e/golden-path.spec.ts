import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

// North-star "party rehearsal": the full real-party chain across separate devices:
// host signup + admin + shift code → guest orders from the landing page → staff signs in
// with a shift code and serves the order → guest tracks it to Served → admin order history.
// The newly signed-up host has no menu yet (menu management #7 is still open), so the guest
// order runs against the seeded demo bar while the signup/shift-code slice proves host setup.
test('golden path: full party rehearsal from host setup to guest served and admin history', async ({
  browser,
  request,
}, testInfo) => {
  const baseURL = (testInfo.project.use.baseURL as string | undefined) ?? 'http://127.0.0.1:4173'
  const suffix = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
  const guestName = `Golden Guest ${suffix}`
  const barName = `Golden Party Bar ${suffix}`
  const slug = `golden-party-${suffix}`
  const email = `golden-host-${suffix}@example.com`

  const hostContext = await browser.newContext({
    baseURL,
    viewport: { width: 1280, height: 800 },
  })
  const guestContext = await browser.newContext({
    baseURL,
    viewport: { width: 390, height: 844 },
  })
  const staffContext = await browser.newContext({
    baseURL,
    viewport: { width: 768, height: 1024 },
  })

  try {
    const hostPage = await hostContext.newPage()

    // 1. Host signs up, sees admin dashboard + guest link/QR, and creates a shift code.
    await hostPage.goto('/signup')
    await expect(hostPage.getByRole('heading', { name: 'Create your bar' })).toBeVisible()
    await hostPage.getByLabel('Email').fill(email)
    await hostPage.getByLabel('Password').fill('password123')
    await hostPage.getByLabel('Bar name').fill(barName)
    await hostPage.getByLabel('Slug').fill(slug)
    await hostPage.getByRole('button', { name: 'Create bar' }).click()
    await expect(hostPage).toHaveURL(/\/admin$/)
    await expect(hostPage.getByRole('heading', { name: barName })).toBeVisible()
    await expect(hostPage.getByRole('link', { name: 'View guest menu' })).toHaveAttribute(
      'href',
      `/b/${slug}`,
    )
    await expect(hostPage.getByRole('region', { name: 'Guest menu link' })).toBeVisible()

    // The new bar's guest menu opens with its name (drinks arrive with menu management #7).
    await hostPage.getByRole('link', { name: 'View guest menu' }).click()
    await expect(hostPage.getByRole('heading', { name: barName })).toBeVisible()
    await hostPage.goBack()

    await hostPage.getByRole('link', { name: 'Shift codes' }).click()
    await expect(hostPage).toHaveURL(/\/admin\/shift-codes$/)
    await expect(hostPage.getByRole('heading', { name: 'Shift codes' })).toBeVisible()
    await hostPage.getByLabel('Label').fill(`Party shift ${suffix}`)
    await hostPage.getByRole('button', { name: 'Create code' }).click()
    const newShiftCode = hostPage.getByRole('region', { name: 'New shift code' })
    await expect(newShiftCode).toBeVisible()
    await expect(newShiftCode.locator('code')).toHaveText(
      /^[A-Z2-9]{4}-[A-Z2-9]{4}-[A-Z2-9]{4}$/,
    )
    await screenshot(hostPage, 'golden-path-host-shift-code.png')

    // Switch this host browser to the seeded demo bar's admin for the party order/history.
    await hostPage.goto('/admin')
    await hostPage.getByRole('button', { name: 'Log out' }).click()
    await expect(hostPage).toHaveURL(/\/login$/)
    await hostPage.getByLabel('Email').fill('demo@example.com')
    await hostPage.getByLabel('Password').fill('demo-password')
    await hostPage.getByRole('button', { name: 'Log in' }).click()
    await expect(hostPage).toHaveURL(/\/admin$/)
    await expect(hostPage.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
    await screenshot(hostPage, 'golden-path-host-admin.png')

    // 2. Guest lands on `/`, enters the bar code, orders drinks and sees Pending.
    const guestPage = await guestContext.newPage()
    await guestPage.goto('/')
    await expect(guestPage.getByRole('heading', { name: 'Homebar' })).toBeVisible()
    await guestPage.getByLabel('Bar code').fill('demo-bar')
    await guestPage.getByRole('button', { name: 'Open menu' }).click()
    await expect(guestPage.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
    await guestPage.getByRole('button', { name: 'Add Negroni' }).click()
    await guestPage.getByRole('button', { name: 'Add Margarita' }).click()
    await guestPage.getByRole('button', { name: 'Cart (2)' }).click()
    const dialog = guestPage.getByRole('dialog', { name: 'Your cart' })
    await dialog.getByLabel('Name (optional)').fill(guestName)
    await dialog.getByRole('button', { name: 'Place order' }).click()
    const success = guestPage.getByRole('status')
    await expect(success.getByRole('heading', { name: 'Order placed' })).toBeVisible()
    await expect(success).toContainText('Total: $23.00')
    await screenshot(guestPage, 'golden-path-order-placed.png')

    // 3. Server-side order snapshot: pending, payment not required (free now), totals + items.
    const token = await guestPage.evaluate(() => localStorage.getItem('homebar_guest_token'))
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
      guest_name: guestName,
    })
    expect(
      newest.items.map(
        (item: { drink_name: string; unit_price_cents: number; quantity: number }) => [
          item.drink_name,
          item.unit_price_cents,
          item.quantity,
        ],
      ),
    ).toEqual([
      ['Negroni', 1200, 1],
      ['Margarita', 1100, 1],
    ])

    await guestPage.getByRole('link', { name: 'My orders' }).click()
    await expect(guestPage.getByRole('heading', { name: 'Your orders' })).toBeVisible()
    const guestCard = guestPage.locator('.order-card').filter({ hasText: 'Negroni' }).first()
    await expect(guestCard.locator('.order-status-badge')).toHaveText('Pending')
    await screenshot(guestPage, 'golden-path-my-orders.png')

    // 4. Staff signs in with the seeded shift code and works the order through served.
    const staffPage = await staffContext.newPage()
    await staffPage.goto('/staff')
    await staffPage.getByLabel('Shift code').fill('DEMO-2345-6789')
    await staffPage.getByRole('button', { name: 'Start shift' }).click()
    await expect(staffPage).toHaveURL(/\/staff\/queue$/)
    await expect(staffPage.getByRole('heading', { name: 'Order queue' })).toBeVisible()
    const staffCard = staffPage.getByRole('listitem').filter({ hasText: guestName }).last()
    await expect(staffCard).toBeVisible()
    await staffCard.getByRole('button', { name: 'Accept' }).click()
    await expect(staffCard.locator('.queue-status')).toHaveText('accepted')
    await staffCard.getByRole('button', { name: 'Start preparing' }).click()
    await expect(staffCard.locator('.queue-status')).toHaveText('preparing')
    await staffCard.getByRole('button', { name: 'Mark ready' }).click()
    await expect(staffCard.locator('.queue-status')).toHaveText('ready')
    await screenshot(staffPage, 'golden-path-staff-ready.png')
    await staffCard.getByRole('button', { name: 'Mark served' }).click()
    await expect(staffPage.getByRole('listitem').filter({ hasText: guestName })).toHaveCount(0)
    await screenshot(staffPage, 'golden-path-staff-served.png')

    // 5. Guest's My orders polls and shows Served with the status history.
    await expect(guestCard.locator('.order-status-badge')).toHaveText('Served', {
      timeout: 10_000,
    })
    await expect(guestCard.locator('.order-history')).toContainText('Served')
    await screenshot(guestPage, 'golden-path-my-orders-served.png')

    // 6. Admin order history shows the served order with its items.
    await hostPage.getByRole('link', { name: 'Order history' }).click()
    await expect(hostPage).toHaveURL(/\/admin\/orders$/)
    await expect(hostPage.getByRole('heading', { name: 'Order history' })).toBeVisible()
    await hostPage.getByLabel('Status').selectOption('served')
    const row = hostPage
      .getByRole('list', { name: 'Orders' })
      .locator(':scope > li')
      .filter({ hasText: guestName })
      .first()
    await expect(row).toBeVisible()
    await expect(row).toContainText('Served')
    await expect(row).toContainText('$23.00')
    await row.locator('summary').click()
    await expect(row).toContainText('Negroni')
    await expect(row).toContainText('Margarita')
    await screenshot(hostPage, 'golden-path-admin-history.png')
  } finally {
    await hostContext.close()
    await guestContext.close()
    await staffContext.close()
  }
})
