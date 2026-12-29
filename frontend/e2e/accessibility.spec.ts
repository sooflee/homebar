import AxeBuilder from '@axe-core/playwright'
import { expect, test, type BrowserContext, type Page } from '@playwright/test'

import { screenshot } from './helpers'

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

test('guest table menu, cart, and confirmation have no critical/serious axe violations', async ({
  page,
}) => {
  await page.goto('/t/demo-table-token')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByText('Table 4')).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'guest table menu')
  await screenshot(page, 'a11y-table-menu.png')

  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await page.getByRole('button', { name: 'Cart (1)' }).click()
  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'guest table cart dialog')
  await screenshot(page, 'a11y-table-cart.png')

  await page.getByLabel('Name (optional)').fill('Axe Guest')
  await page.getByRole('button', { name: 'Place order' }).click()
  const success = page.getByRole('status', { name: 'Order confirmation' })
  await expect(success).toBeVisible()
  await expect(success).toContainText('Table 4')
  await expectNoSeriousAxeViolations(page, 'guest table order confirmation')
  await screenshot(page, 'a11y-table-confirmation.png')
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

test('staff table sessions and table filter have no critical/serious axe violations', async ({
  context,
  page,
}) => {
  await signInAsDemoStaff(context)
  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Table sessions' })).toBeVisible()
  const filter = page.getByLabel('Filter by table')
  await expect(filter).toBeVisible()
  await filter.selectOption({ label: 'Table 4' })
  await expect(filter).toHaveValue('table-demo-4')
  await expectNoSeriousAxeViolations(page, 'staff table sessions and filter')
  await screenshot(page, 'a11y-staff-table-sessions.png')
})

test('staff menu manager page has no critical/serious axe violations', async ({
  context,
  page,
}) => {
  await signInAsDemoStaff(context)
  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Categories' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Menu items' })).toBeVisible()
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
  await expect(page.getByRole('heading', { name: 'Create your restaurant' })).toBeVisible()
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

test('admin tables and table QR pages have no critical/serious axe violations', async ({
  context,
  page,
}) => {
  await signInAsDemoAdmin(context)
  await page.goto('/admin/tables')
  await expect(page.getByRole('heading', { name: 'Tables' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Tables list' })).toBeVisible()
  await expect(page.getByRole('radio', { name: 'Table 4' })).toBeChecked()
  await expect(page.getByRole('img', { name: 'QR code for table 4' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'admin tables page')
  await screenshot(page, 'a11y-admin-tables.png')

  await page.goto('/admin/tables/qr')
  await expect(page.getByRole('heading', { name: 'Table QR codes' })).toBeVisible()
  await expect(page.getByRole('radio', { name: 'Table 4' })).toBeChecked()
  await expect(page.getByRole('img', { name: 'QR code for table 4' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'admin table QR page')
  await screenshot(page, 'a11y-admin-table-qr.png')

  await page.getByRole('radio', { name: 'Table 12 (inactive)' }).click()
  await expect(
    page.getByText('Table 12 is inactive — reactivate it to generate a QR code.'),
  ).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'admin table QR inactive state')
  await screenshot(page, 'a11y-admin-table-qr-inactive.png')
})

test('bar settings page has no critical/serious axe violations', async ({ context, page }) => {
  await signInAsDemoAdmin(context)
  await page.goto('/admin/settings')
  await expect(page.getByRole('heading', { name: 'Restaurant settings' })).toBeVisible()
  await expect(page.getByLabel('Name')).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'bar settings page')
  await screenshot(page, 'a11y-admin-settings.png')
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
  await expect(page.getByRole('heading', { name: 'Restaurant not found' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'bar not found')
})
