import { expect, test, type BrowserContext, type Page } from '@playwright/test'

import { screenshot } from './helpers'

test.use({ timezoneId: 'UTC' })

async function loginHistoryHost(page: Page): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Email').fill('history-host@example.com')
  await page.getByLabel('Password').fill('history-password-123')
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/admin$/)
}

async function signupAdmin(context: BrowserContext): Promise<void> {
  const id = crypto.randomUUID().slice(0, 8)
  const response = await context.request.post('/api/auth/signup', {
    data: {
      email: `admin-${id}@example.com`,
      password: 'password123',
      bar_name: `Bar ${id}`,
      slug: `bar-${id}`,
    },
  })
  expect(response.status()).toBe(201)
}

test('signed-out visitor is redirected to login', async ({ page }) => {
  await page.goto('/admin/orders')
  await expect(page).toHaveURL(/\/login\?next=%2Fadmin%2Forders$/)
  await expect(page.getByText('Log in to continue')).toBeVisible()
})

test('admin dashboard links to order history and shift codes; new bar shows empty history', async ({
  context,
  page,
}) => {
  await signupAdmin(context)

  await page.goto('/admin')
  const nav = page.getByRole('navigation', { name: 'Admin sections' })
  const ordersLink = nav.getByRole('link', { name: 'Order history' })
  const shiftCodesLink = nav.getByRole('link', { name: 'Shift codes' })
  await expect(ordersLink).toBeVisible()
  await expect(ordersLink).toHaveAttribute('href', '/admin/orders')
  await expect(shiftCodesLink).toBeVisible()
  await expect(shiftCodesLink).toHaveAttribute('href', '/admin/shift-codes')
  await screenshot(page, 'admin-page-links.png')

  await ordersLink.click()
  await expect(page).toHaveURL(/\/admin\/orders$/)
  await expect(page.getByRole('heading', { name: 'Order history' })).toBeVisible()
  await expect(page.getByText('No orders yet.')).toBeVisible()
  await expect(page.getByText('Showing 0 of 0 orders')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Load more' })).toHaveCount(0)
  await screenshot(page, 'admin-orders-empty.png')
})

test('host reviews history: newest first, expand items, filter status, load more', async ({
  page,
}) => {
  await loginHistoryHost(page)

  await page.getByRole('link', { name: 'Order history' }).click()
  await expect(page.getByRole('heading', { name: 'Order history' })).toBeVisible()
  await expect(page.getByText('History Bar')).toBeVisible()
  await expect(page.getByText('Showing 20 of 24 orders')).toBeVisible()

  const list = page.getByRole('list', { name: 'Orders' })
  const rows = list.locator(':scope > li')
  await expect(rows).toHaveCount(20)
  await expect(rows.nth(0)).toContainText('Sam')
  await expect(rows.nth(0)).toContainText('Pending')
  await expect(rows.nth(0)).toContainText('$9.00')
  await expect(rows.nth(0)).toContainText('Payment: Not required')
  await expect(rows.nth(1)).toContainText('Alex')
  await expect(rows.nth(1)).toContainText('Preparing')
  await expect(rows.nth(1)).toContainText('$23.00')
  await expect(rows.nth(1)).toContainText('Payment: Not required')
  await expect(rows.nth(2)).toContainText('Alex')
  await expect(rows.nth(2)).toContainText('Served')
  await expect(rows.nth(2)).toContainText('Free')
  await expect(rows.nth(2)).toContainText('Payment: Not required')
  await expect(list).not.toContainText('No payment')
  await expect(rows.nth(1).getByText('Show items')).toBeVisible()
  await expect(rows.nth(1).getByText('Hide items')).toBeHidden()
  await screenshot(page, 'admin-orders-list.png')

  const preparing = rows.nth(1)
  await preparing.locator('summary').click()
  await expect(preparing.getByText('Hide items')).toBeVisible()
  await expect(preparing.getByText('Show items')).toBeHidden()
  await expect(preparing).toContainText('Negroni')
  await expect(preparing).toContainText('Margarita')
  await expect(preparing).toContainText('extra orange')
  await expect(preparing).toContainText('No ice please')
  await expect(preparing.getByText('Created')).toBeVisible()
  await expect(preparing.getByText('Updated')).toBeVisible()
  await expect(preparing.locator('.order-times time')).toHaveCount(2)
  await screenshot(page, 'admin-orders-expanded.png')

  await page.getByLabel('Status').selectOption('served')
  await expect(page.getByText('Showing 20 of 22 orders')).toBeVisible()
  await expect(list).not.toContainText('Sam')
  await screenshot(page, 'admin-orders-filtered.png')

  await page.getByLabel('Status').selectOption('cancelled')
  await expect(page.getByText('No orders with this status.')).toBeVisible()
  await expect(page.getByText('Showing 0 of 0 orders')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Load more' })).toHaveCount(0)
  await screenshot(page, 'admin-orders-filter-empty.png')

  await page.getByLabel('Status').selectOption('')
  await expect(page.getByText('Showing 20 of 24 orders')).toBeVisible()
  await page.getByRole('button', { name: 'Load more' }).click()
  await expect(page.getByText('Showing 24 of 24 orders')).toBeVisible()
  await expect(list).toContainText('History Guest 01')
  await expect(page.getByRole('button', { name: 'Load more' })).toHaveCount(0)
  await screenshot(page, 'admin-orders-load-more.png')
})

test('order rows show a visible expand affordance that toggles with click and keyboard', async ({
  page,
}) => {
  await loginHistoryHost(page)
  await page.getByRole('link', { name: 'Order history' }).click()
  await expect(page.getByRole('heading', { name: 'Order history' })).toBeVisible()
  await expect(page.getByText('Showing 20 of 24 orders')).toBeVisible()

  const list = page.getByRole('list', { name: 'Orders' })
  const rows = list.locator(':scope > li')
  await expect(rows).toHaveCount(20)
  const rowCount = await rows.count()
  for (let index = 0; index < rowCount; index += 1) {
    await expect(rows.nth(index).locator('summary').getByText('Show items')).toBeVisible()
    await expect(rows.nth(index).locator('summary').getByText('Hide items')).toBeHidden()
  }
  await screenshot(page, 'admin-orders-collapsed-affordance.png')

  const preparing = rows.nth(1)
  await preparing.locator('summary').click()
  await expect(preparing.getByText('Hide items')).toBeVisible()
  await expect(preparing.getByText('Show items')).toBeHidden()
  await expect(preparing).toContainText('Negroni')
  await expect(preparing).toContainText('Margarita')
  await expect(preparing).toContainText('extra orange')
  await expect(preparing).toContainText('No ice please')
  await expect(preparing.getByText('Created')).toBeVisible()
  await expect(preparing.getByText('Updated')).toBeVisible()
  await expect(preparing.locator('.order-times time')).toHaveCount(2)
  await screenshot(page, 'admin-orders-expanded.png')

  const pending = rows.nth(0)
  await pending.locator('summary').focus()
  await page.keyboard.press('Enter')
  await expect(pending.locator('details')).toHaveAttribute('open', '')
  await expect(pending.getByText('Hide items')).toBeVisible()
  await expect(pending.getByText('Show items')).toBeHidden()
})

test('host filters order history by date range, combines status, handles invalid range and clears', async ({
  page,
}) => {
  await loginHistoryHost(page)
  await page.getByRole('link', { name: 'Order history' }).click()
  await expect(page.getByRole('heading', { name: 'Order history' })).toBeVisible()
  await expect(page.getByText('Showing 20 of 24 orders')).toBeVisible()

  const list = page.getByRole('list', { name: 'Orders' })
  const rows = list.locator(':scope > li')
  const from = page.getByLabel('From', { exact: true })
  const to = page.getByLabel('To', { exact: true })
  await expect(page.getByText('Dates use your local time.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Clear dates' })).toHaveCount(0)

  await from.fill('2026-12-01')
  await to.fill('2026-12-01')
  await expect(page.getByText('Showing 20 of 21 orders')).toBeVisible()
  await expect(rows).toHaveCount(20)
  await expect(rows.nth(0)).toContainText('History Guest 21')
  await expect(list).not.toContainText('Sam')
  await screenshot(page, 'admin-orders-date-filtered.png')

  await page.getByLabel('Status').selectOption('pending')
  await expect(page.getByText('No orders with this status.')).toBeVisible()
  await expect(page.getByText('Showing 0 of 0 orders')).toBeVisible()
  await page.getByLabel('Status').selectOption('')
  await expect(page.getByText('Showing 20 of 21 orders')).toBeVisible()

  await from.fill('2026-12-02')
  await to.fill('2026-12-02')
  await expect(page.getByText('No orders in this date range.')).toBeVisible()
  await expect(page.getByText('Showing 0 of 0 orders')).toBeVisible()

  await from.fill('2026-12-21')
  await to.fill('2026-12-01')
  await expect(page.getByRole('alert')).toHaveText('Start date must be on or before end date.')
  await expect(list).toHaveCount(0)
  await screenshot(page, 'admin-orders-date-invalid.png')

  await page.getByRole('button', { name: 'Clear dates' }).click()
  await expect(from).toHaveValue('')
  await expect(to).toHaveValue('')
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.getByText('Showing 20 of 24 orders')).toBeVisible()
  await screenshot(page, 'admin-orders-date-cleared.png')
})

test.describe('local-timezone date filtering', () => {
  test.use({ timezoneId: 'America/Los_Angeles', locale: 'en-US' })

  test('host filtering by local dates sees orders from that local day', async ({ page }) => {
    await loginHistoryHost(page)
    await page.getByRole('link', { name: 'Order history' }).click()
    await expect(page.getByRole('heading', { name: 'Order history' })).toBeVisible()
    await expect(page.getByText('Dates use your local time.')).toBeVisible()

    const list = page.getByRole('list', { name: 'Orders' })
    const rows = list.locator(':scope > li')
    const from = page.getByLabel('From', { exact: true })
    const to = page.getByLabel('To', { exact: true })

    await from.fill('2026-12-20')
    await to.fill('2026-12-20')
    await expect(page.getByText('Showing 3 of 3 orders')).toBeVisible()
    await expect(rows).toHaveCount(3)
    for (let index = 0; index < 3; index += 1) {
      await expect(rows.nth(index)).toContainText('12/20/2026')
    }
    await expect(list).toContainText('Sam')
    await expect(list).toContainText('Alex')
    await expect(list).not.toContainText('History Guest 01')
    await screenshot(page, 'admin-orders-local-date-filtered.png')

    await page.getByRole('button', { name: 'Clear dates' }).click()
    await expect(from).toHaveValue('')
    await expect(to).toHaveValue('')
    await expect(page.getByRole('alert')).toHaveCount(0)
    await expect(page.getByText('Showing 20 of 24 orders')).toBeVisible()
    await screenshot(page, 'admin-orders-local-date-cleared.png')
  })
})
