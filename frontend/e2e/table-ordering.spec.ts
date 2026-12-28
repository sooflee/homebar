import { expect, test, type APIRequestContext } from '@playwright/test'

import { screenshot } from './helpers'

const BASE_URL_FALLBACK = 'http://127.0.0.1:4173'
const TABLE_E2E_PENDING = 'Table QR feature slices (#348-#353) are not present yet'

/**
 * The table QR feature is owned by parallel slices (#348/#350/#352/#353). This test-lane
 * PR stays scoped to coverage and activates these tests automatically once the public table
 * endpoint exists.
 */
async function tableQrAvailable(request: APIRequestContext): Promise<boolean> {
  try {
    return (await request.get('/api/bars/tables/demo-table-1-token')).ok()
  } catch {
    return false
  }
}

async function cancelGuestOrder(request: APIRequestContext, guestName: string): Promise<void> {
  try {
    await request.post('/api/staff/session', { data: { code: 'DEMO-2345-6789' } })
    const response = await request.get('/api/staff/orders?status=all&limit=200')
    if (!response.ok()) return
    const { orders } = (await response.json()) as {
      orders: Array<{ id: string; guest_name: string; status: string }>
    }
    for (const { id, guest_name, status } of orders) {
      if (guest_name === guestName && status === 'pending') {
        await request.patch(`/api/staff/orders/${id}`, { data: { status: 'cancelled' } })
      }
    }
  } catch {
    // Best-effort cleanup so repeated e2e runs do not grow the shared queue.
  }
}

test('guest scans an active table QR, orders, and staff/admin see the table', async ({
  browser,
  request,
}, testInfo) => {
  test.skip(!(await tableQrAvailable(request)), TABLE_E2E_PENDING)
  const baseURL = (testInfo.project.use.baseURL as string | undefined) ?? BASE_URL_FALLBACK
  const suffix = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
  const guestName = `Table Guest ${suffix}`
  const mobile = { baseURL, viewport: { width: 390, height: 844 } }
  const guestContext = await browser.newContext(mobile)
  const staffContext = await browser.newContext(mobile)
  const adminContext = await browser.newContext({
    baseURL,
    viewport: { width: 1280, height: 800 },
  })

  try {
    const guestPage = await guestContext.newPage()
    await guestPage.goto('/t/demo-table-1-token')
    await expect(guestPage.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
    await expect(guestPage.getByText('Table 1', { exact: true })).toBeVisible()
    await expect(guestPage.getByRole('heading', { name: 'Classics' })).toBeVisible()
    await screenshot(guestPage, 'table-ordering-menu.png')

    await guestPage.getByRole('button', { name: 'Add Negroni' }).click()
    await guestPage.getByRole('button', { name: 'Cart (1)' }).click()
    const cart = guestPage.getByRole('dialog', { name: 'Your cart' })
    await expect(cart).toBeVisible()
    await expect(cart).toContainText('Negroni')
    await screenshot(guestPage, 'table-ordering-cart.png')

    await guestPage.getByLabel('Name (optional)').fill(guestName)
    await guestPage.getByRole('button', { name: 'Place order' }).click()
    const confirmation = guestPage.getByRole('status', { name: 'Order confirmation' })
    await expect(confirmation).toBeVisible()
    await expect(confirmation.getByRole('heading', { name: 'Order placed' })).toBeVisible()
    await expect(confirmation.getByText('Table 1', { exact: true })).toBeVisible()
    await expect(confirmation).toContainText('Status: Pending')
    await expect(confirmation).not.toContainText('Payment:')
    await screenshot(guestPage, 'table-ordering-confirmation.png')

    const staffPage = await staffContext.newPage()
    await staffPage.goto('/staff')
    await staffPage.getByLabel('Shift code').fill('DEMO-2345-6789')
    await staffPage.getByRole('button', { name: 'Start shift' }).click()
    await expect(staffPage).toHaveURL(/\/staff\/queue$/)
    await expect(staffPage.getByRole('heading', { name: 'Order queue' })).toBeVisible()
    const card = staffPage.locator('.queue-card').filter({ hasText: guestName })
    await expect(card).toBeVisible()
    await expect(card.getByText('Table 1', { exact: true })).toBeVisible()
    await expect(card).toContainText('1 × Negroni')
    await screenshot(staffPage, 'table-ordering-staff-queue.png')

    const adminPage = await adminContext.newPage()
    await adminPage.goto('/admin/tables')
    await expect(adminPage).toHaveURL(/\/login/)
    await adminPage.getByLabel('Email').fill('demo@example.com')
    await adminPage.getByLabel('Password').fill('demo-password')
    await adminPage.getByRole('button', { name: 'Log in' }).click()
    await expect(adminPage).toHaveURL(/\/admin\/tables$/)
    await expect(adminPage.getByRole('heading', { name: 'Tables' })).toBeVisible()
    const list = adminPage.getByRole('region', { name: 'Tables list' })
    const table1Row = list.locator('li').filter({ hasText: 'Table 1' })
    await expect(table1Row).toContainText('Active')
    await expect(table1Row).toContainText('/t/demo-table-1-token')
    await expect(list.locator('li').filter({ hasText: 'Table 3' })).toContainText('Inactive')
    await adminPage.getByRole('button', { name: 'Show QR code for Table 1' }).click()
    const qrDialog = adminPage.getByRole('dialog', { name: 'QR code for Table 1' })
    await expect(qrDialog.getByRole('img', { name: 'QR code for Table 1' })).toBeVisible()
    await screenshot(adminPage, 'table-ordering-admin-tables.png')
  } finally {
    await cancelGuestOrder(staffContext.request, guestName)
    await guestContext.close()
    await staffContext.close()
    await adminContext.close()
  }
})

test('invalid and inactive table QR codes show a recovery state', async ({ page, request }) => {
  test.skip(!(await tableQrAvailable(request)), TABLE_E2E_PENDING)
  await page.goto('/t/not-a-real-token')
  await expect(page.getByRole('heading', { name: 'Table unavailable' })).toBeVisible()
  const backLink = page.getByRole('link', { name: 'Back to Opentap' })
  await expect(backLink).toBeVisible()
  await expect(backLink).toHaveAttribute('href', '/')
  await screenshot(page, 'table-ordering-invalid-qr.png')

  await backLink.click()
  await expect(page.getByRole('heading', { name: 'Opentap' })).toBeVisible()

  await page.goto('/t/demo-table-3-token')
  await expect(page.getByRole('heading', { name: 'Table unavailable' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Back to Opentap' })).toBeVisible()
  await screenshot(page, 'table-ordering-inactive-qr.png')
})

test('legacy bar-slug guest flow stays unchanged with payments flag off', async ({ page }) => {
  const suffix = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
  const guestName = `Legacy Guest ${suffix}`
  try {
    await page.goto('/b/demo-bar')
    await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
    await expect(page.locator('.menu-table')).toHaveCount(0)

    await page.getByRole('button', { name: 'Add Margarita' }).click()
    await page.getByRole('button', { name: 'Cart (1)' }).click()
    const cart = page.getByRole('dialog', { name: 'Your cart' })
    await expect(cart).toBeVisible()
    await page.getByLabel('Name (optional)').fill(guestName)
    await page.getByRole('button', { name: 'Place order' }).click()

    const confirmation = page.getByRole('status', { name: 'Order confirmation' })
    await expect(confirmation).toBeVisible()
    await expect(confirmation.getByRole('heading', { name: 'Order placed' })).toBeVisible()
    await expect(confirmation).not.toContainText('Payment:')
    await expect(confirmation.locator('.order-success-table')).toHaveCount(0)
    await screenshot(page, 'table-ordering-legacy-guest.png')
  } finally {
    await cancelGuestOrder(page.request, guestName)
  }
})
