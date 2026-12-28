import AxeBuilder from '@axe-core/playwright'
import {
  expect,
  test,
  type APIRequestContext,
  type BrowserContext,
  type Page,
} from '@playwright/test'

import { screenshot } from './helpers'

const TABLE_E2E_PENDING = 'Table QR feature slices (#348-#353) are not present yet'

async function cancelGuestOrder(request: APIRequestContext, guestName: string): Promise<void> {
  try {
    await request.post('/api/staff/session', { data: { code: 'DEMO-2345-6789' } })
    const response = await request.get('/api/staff/orders?status=all&limit=200')
    if (!response.ok()) return
    const { orders } = (await response.json()) as {
      orders: Array<{ id: string; guest_name: string; status: string }>
    }
    for (const order of orders) {
      if (order.guest_name === guestName && order.status === 'pending') {
        await request.patch(`/api/staff/orders/${order.id}`, { data: { status: 'cancelled' } })
      }
    }
  } catch {
    // Best-effort cleanup so repeated e2e runs do not grow the shared queue.
  }
}

async function expectNoSeriousAxeViolations(page: Page, surface: string): Promise<void> {
  const results = await new AxeBuilder({ page }).analyze()
  const blocking = results.violations.filter(
    (violation) => violation.impact === 'critical' || violation.impact === 'serious',
  )
  const details = blocking
    .map((violation) => {
      const targets = violation.nodes.map((node) => node.target.join(' ')).join(', ')
      return `${violation.impact}:${violation.id} — ${violation.help} (${targets})`
    })
    .join('\n')
  expect(
    blocking,
    `${surface} has critical/serious axe violations:\n${details}`,
  ).toEqual([])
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

test('landing page has no critical/serious axe violations', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Opentap' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Open menu' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'landing page')
  await screenshot(page, 'a11y-landing.png')
})

test('guest menu and cart dialog have no critical/serious axe violations', async ({
  page,
}) => {
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'guest menu')
  await screenshot(page, 'a11y-guest-menu.png')

  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await page.getByRole('button', { name: 'Cart (1)' }).click()
  await expect(page.getByRole('dialog', { name: 'Your cart' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'guest cart dialog')
  await screenshot(page, 'a11y-guest-cart.png')
})

test('guest table menu and confirmation have no critical/serious axe violations', async ({
  page,
}) => {
  test.skip(
    !(await page.request.get('/api/bars/tables/demo-table-1-token')).ok(),
    TABLE_E2E_PENDING,
  )
  const guestName = `A11y Table Guest ${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
  try {
    await page.goto('/t/demo-table-1-token')
    await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
    await expect(page.getByText('Table 1', { exact: true })).toBeVisible()
    await expectNoSeriousAxeViolations(page, 'guest table menu')
    await screenshot(page, 'a11y-table-menu.png')

    await page.getByRole('button', { name: 'Add Negroni' }).click()
    await page.getByRole('button', { name: 'Cart (1)' }).click()
    await expect(page.getByRole('dialog', { name: 'Your cart' })).toBeVisible()
    await page.getByLabel('Name (optional)').fill(guestName)
    await page.getByRole('button', { name: 'Place order' }).click()
    const confirmation = page.getByRole('status', { name: 'Order confirmation' })
    await expect(confirmation).toBeVisible()
    await expect(confirmation.getByText('Table 1', { exact: true })).toBeVisible()
    await expectNoSeriousAxeViolations(page, 'guest table order confirmation')
    await screenshot(page, 'a11y-table-confirmation.png')
  } finally {
    await cancelGuestOrder(page.request, guestName)
  }
})

test('my orders page has no critical/serious axe violations', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('homebar_guest_token', 'demo-guest-token')
  })
  await page.goto('/b/demo-bar/orders')
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  await expect(page.locator('.order-card').first()).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'my orders page')
  await screenshot(page, 'a11y-my-orders.png')
})

test('staff login page has no critical/serious axe violations', async ({ page }) => {
  await page.goto('/staff')
  await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'staff login page')
  await screenshot(page, 'a11y-staff-login.png')
})

test('staff queue page has no critical/serious axe violations', async ({ context, page }) => {
  await signInAsDemoStaff(context)
  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'New walk-up order' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'staff queue page')
  await screenshot(page, 'a11y-staff-queue.png')
})

test('staff queue with table orders has no critical/serious axe violations', async ({
  context,
  page,
}) => {
  await signInAsDemoStaff(context)
  const response = await context.request.get('/api/staff/orders')
  const orders = response.ok()
    ? ((await response.json()) as { orders?: Array<{ table_label?: string }> }).orders ?? []
    : []
  test.skip(
    !orders.some((order) => order.table_label === 'Table 1'),
    TABLE_E2E_PENDING,
  )
  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
  await expect(page.getByText('Table 1', { exact: true }).first()).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'staff table queue')
  await screenshot(page, 'a11y-staff-table-queue.png')
})

test('staff menu manager page has no critical/serious axe violations', async ({
  context,
  page,
}) => {
  await signInAsDemoStaff(context)
  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Categories' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Drinks' })).toBeVisible()
  await expect(page.getByText('Negroni', { exact: true })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'staff menu manager page')
  await screenshot(page, 'a11y-staff-menu.png')
})

test('admin menu manager page has no critical/serious axe violations', async ({
  context,
  page,
}) => {
  await signInAsDemoAdmin(context)
  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  await expect(page.getByText('The Home Bar')).toBeVisible()
  await expect(page.getByText('Negroni', { exact: true })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'admin menu manager page')
  await screenshot(page, 'a11y-admin-menu.png')
})

test('open feedback dialog has no critical/serious axe violations', async ({ page }) => {
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await page.getByRole('button', { name: 'Send feedback' }).click()
  await expect(page.getByRole('dialog', { name: 'Send feedback' })).toBeVisible()
  await expect(page.getByLabel('Type')).toBeVisible()
  await expect(page.getByLabel('Message')).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'open feedback dialog')
  await screenshot(page, 'a11y-feedback-dialog.png')
})

test('open walk-up order form has no critical/serious axe violations', async ({
  context,
  page,
}) => {
  await signInAsDemoStaff(context)
  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
  const toggle = page.getByRole('button', { name: 'New walk-up order' })
  await toggle.click()
  await expect(toggle).toHaveAttribute('aria-expanded', 'true')
  const form = page.getByRole('region', { name: 'New walk-up order' })
  await expect(form).toBeVisible()
  await expect(form.getByText('Margarita', { exact: true })).toBeVisible()
  await form.getByLabel('Quantity for Margarita').fill('1')
  await expect(form.getByLabel('Note for Margarita (optional)')).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'open walk-up order form')
  await screenshot(page, 'a11y-walkup-form.png')
})

test('admin login and signup pages have no critical/serious axe violations', async ({
  page,
}) => {
  await page.goto('/login')
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'admin login page')
  await screenshot(page, 'a11y-admin-login.png')

  await page.goto('/signup')
  await expect(page.getByRole('heading', { name: 'Create your bar' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'admin signup page')
  await screenshot(page, 'a11y-admin-signup.png')
})

test('admin dashboard has no critical/serious axe violations', async ({ context, page }) => {
  await signInAsDemoAdmin(context)
  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Guest menu link' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'admin dashboard')
  await screenshot(page, 'a11y-admin-dashboard.png')
})

test('bar settings page has no critical/serious axe violations', async ({ context, page }) => {
  await signInAsDemoAdmin(context)
  await page.goto('/admin/settings')
  await expect(page.getByRole('heading', { name: 'Bar settings' })).toBeVisible()
  await expect(page.getByLabel('Name')).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'bar settings page')
  await screenshot(page, 'a11y-admin-settings.png')
})

test('admin tables page has no critical/serious axe violations', async ({
  context,
  page,
}) => {
  await signInAsDemoAdmin(context)
  const tablesResponse = await context.request.get('/api/admin/tables')
  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  const adminNav = page.getByRole('navigation', { name: 'Admin sections' })
  const hasTablesLink = (await adminNav.getByRole('link', { name: 'Tables' }).count()) > 0
  test.skip(!tablesResponse.ok() || !hasTablesLink, TABLE_E2E_PENDING)
  await page.goto('/admin/tables')
  await expect(page.getByRole('heading', { name: 'Tables' })).toBeVisible()
  const list = page.getByRole('region', { name: 'Tables list' })
  await expect(list.getByText('Table 1', { exact: true })).toBeVisible()
  await expect(list.getByText('Inactive', { exact: true })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'admin tables page')
  await screenshot(page, 'a11y-admin-tables.png')
})

test('order history page has no critical/serious axe violations', async ({ context, page }) => {
  await signInAsDemoAdmin(context)
  await page.goto('/admin/orders')
  await expect(page.getByRole('heading', { name: 'Order history' })).toBeVisible()
  await expect(page.getByText(/Showing \d+ of \d+ orders/)).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'order history page')
  await screenshot(page, 'a11y-admin-orders.png')
})

test('shift codes page has no critical/serious axe violations', async ({ context, page }) => {
  await signInAsDemoAdmin(context)
  await page.goto('/admin/shift-codes')
  await expect(page.getByRole('heading', { name: 'Shift codes' })).toBeVisible()
  await expect(page.getByLabel('Label')).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'shift codes page')
  await screenshot(page, 'a11y-admin-shift-codes.png')
})

test('not-found pages have no critical/serious axe violations', async ({ page }) => {
  await page.goto('/this-page-does-not-exist')
  await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'page not found')
  await screenshot(page, 'a11y-not-found.png')

  await page.goto('/b/does-not-exist')
  await expect(page.getByRole('heading', { name: 'Bar not found' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'bar not found')
})
