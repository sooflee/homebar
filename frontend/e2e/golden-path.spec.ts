import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

// North-star "party rehearsal": one newly signed-up bar runs the full real-party chain
// across separate devices: host signup + admin + shift code → staff signs in and builds
// the menu (category + available drink) via /staff/menu → guest opens the new bar from the
// landing page and orders → staff serves the order through the queue → guest tracks it to
// Served → admin order history shows the order and its items on the same bar.
test('golden path: single-bar party rehearsal from signup and menu to served and admin history', async ({
  browser,
  request,
}, testInfo) => {
  const baseURL = (testInfo.project.use.baseURL as string | undefined) ?? 'http://127.0.0.1:4173'
  const suffix = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
  const guestName = `Golden Guest ${suffix}`
  const barName = `Golden Party Bar ${suffix}`
  const slug = `golden-party-${suffix}`
  const email = `golden-host-${suffix}@example.com`
  const categoryName = `Party Cocktails ${suffix}`
  const drinkName = `Golden Spritz ${suffix}`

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
    await expect(hostPage.getByRole('heading', { name: 'Create your restaurant' })).toBeVisible()
    await hostPage.getByLabel('Email').fill(email)
    await hostPage.getByLabel('Password').fill('password123')
    await hostPage.getByLabel('Restaurant name').fill(barName)
    await hostPage.getByLabel('Slug').fill(slug)
    await hostPage.getByRole('button', { name: 'Create restaurant' }).click()
    await expect(hostPage).toHaveURL(/\/admin$/)
    await expect(hostPage.getByRole('heading', { name: barName })).toBeVisible()
    await expect(hostPage.getByRole('link', { name: 'View guest menu' })).toHaveAttribute(
      'href',
      `/b/${slug}`,
    )
    await expect(hostPage.getByRole('region', { name: 'Guest menu link' })).toBeVisible()
    await screenshot(hostPage, 'golden-path-host-admin.png')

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
    const shiftCode = (await newShiftCode.locator('code').innerText()).trim()
    await screenshot(hostPage, 'golden-path-host-shift-code.png')

    // 2. Staff signs in with the new bar's shift code and builds its menu.
    const staffPage = await staffContext.newPage()
    await staffPage.goto('/staff')
    await staffPage.getByLabel('Shift code').fill(shiftCode)
    await staffPage.getByRole('button', { name: 'Start shift' }).click()
    await expect(staffPage).toHaveURL(/\/staff\/queue$/)
    await expect(staffPage.getByRole('heading', { name: 'Order queue' })).toBeVisible()
    await expect(staffPage.getByText(barName)).toBeVisible()

    await staffPage.goto('/staff/menu')
    await expect(staffPage.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
    await expect(staffPage.getByText(barName)).toBeVisible()
    await expect(staffPage.getByText('No categories yet.')).toBeVisible()

    const categoriesSection = staffPage
      .locator('section')
      .filter({ has: staffPage.getByRole('heading', { name: 'Categories' }) })
    const drinksSection = staffPage
      .locator('section')
      .filter({ has: staffPage.getByRole('heading', { name: 'Menu items' }) })

    await categoriesSection.getByLabel('Category name').fill(categoryName)
    await categoriesSection.getByRole('button', { name: 'Add category' }).click()
    await expect(
      categoriesSection.getByRole('listitem').filter({ hasText: categoryName }),
    ).toBeVisible()

    await drinksSection.getByLabel('Item name').fill(drinkName)
    await drinksSection.getByLabel('Category').selectOption({ label: categoryName })
    await drinksSection.getByLabel('Price').fill('9.50')
    await expect(drinksSection.getByRole('checkbox', { name: 'Available' })).toBeChecked()
    await drinksSection.getByRole('button', { name: 'Add item' }).click()
    const createdDrink = drinksSection.getByRole('listitem').filter({ hasText: drinkName })
    await expect(createdDrink).toBeVisible()
    await expect(createdDrink).toContainText('$9.50')
    await expect(createdDrink).toContainText('Available')
    await expect(createdDrink).toContainText(categoryName)
    await screenshot(staffPage, 'golden-path-staff-menu.png')

    // 3. Guest lands on `/`, enters the new bar code, orders drinks and sees Pending.
    const guestPage = await guestContext.newPage()
    await guestPage.goto('/')
    await expect(guestPage.getByRole('heading', { name: 'Opentap' })).toBeVisible()
    await guestPage.getByLabel('Restaurant link or slug').fill(slug)
    await guestPage.getByRole('button', { name: 'Open menu' }).click()
    await expect(guestPage.getByRole('heading', { name: barName })).toBeVisible()
    await expect(guestPage.getByRole('heading', { name: categoryName })).toBeVisible()
    const guestDrink = guestPage.getByRole('listitem').filter({ hasText: drinkName })
    await expect(guestDrink).toBeVisible()
    await expect(guestDrink).toContainText('$9.50')

    await guestPage.getByRole('button', { name: `Add ${drinkName}` }).click()
    await guestPage.getByRole('button', { name: `Add ${drinkName}` }).click()
    await guestPage.getByRole('button', { name: 'Cart (2)' }).click()
    const dialog = guestPage.getByRole('dialog', { name: 'Your cart' })
    await dialog.getByLabel('Name (optional)').fill(guestName)
    await dialog.getByRole('button', { name: 'Place order' }).click()
    const success = guestPage.getByRole('status', { name: 'Order confirmation' })
    await expect(success.getByRole('heading', { name: 'Order placed' })).toBeVisible()
    await expect(success).toContainText('Total: $19.00')
    await screenshot(guestPage, 'golden-path-order-placed.png')

    // Server-side order snapshot: pending, payment not required (free now), totals + items.
    const token = await guestPage.evaluate(() => localStorage.getItem('homebar_guest_token'))
    expect(token).toBeTruthy()
    const apiOrders = await request.get(
      `/api/bars/${slug}/orders?guest_token=${encodeURIComponent(token ?? '')}`,
    )
    expect(apiOrders.ok()).toBeTruthy()
    const data = await apiOrders.json()
    const newest = data.orders[0]
    expect(newest).toMatchObject({
      status: 'pending',
      payment_status: 'not_required',
      total_cents: 1900,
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
    ).toEqual([[drinkName, 950, 2]])

    await guestPage.getByRole('link', { name: 'My orders' }).click()
    await expect(guestPage.getByRole('heading', { name: 'Your orders' })).toBeVisible()
    const guestCard = guestPage.locator('.order-card').filter({ hasText: drinkName }).first()
    await expect(guestCard.locator('.order-status-badge')).toHaveText('Pending')
    await screenshot(guestPage, 'golden-path-my-orders.png')

    // 4. Staff works the order through the queue until served.
    await staffPage.goto('/staff/queue')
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
    await expect(staffPage.getByText('No active orders')).toBeVisible()
    await screenshot(staffPage, 'golden-path-staff-served.png')

    // 5. Guest's My orders polls and shows Served with the status history.
    await expect(guestCard.locator('.order-status-badge')).toHaveText('Served', {
      timeout: 10_000,
    })
    await expect(guestCard.locator('.order-history')).toContainText('Served')
    await screenshot(guestPage, 'golden-path-my-orders-served.png')

    // 6. Admin order history shows the served order with its items on the same bar.
    await hostPage.goto('/admin')
    await expect(hostPage.getByRole('heading', { name: barName })).toBeVisible()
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
    await expect(row).toContainText('$19.00')
    await row.locator('summary').click()
    await expect(row).toContainText(drinkName)
    await screenshot(hostPage, 'golden-path-admin-history.png')
  } finally {
    await hostContext.close()
    await guestContext.close()
    await staffContext.close()
  }
})
