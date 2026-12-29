import { expect, test, type BrowserContext } from '@playwright/test'

import { screenshot } from './helpers'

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

test('landing, guest menu, orders, and not-found pages have descriptive titles', async ({
  page,
}) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Opentap' })).toBeVisible()
  await expect(page).toHaveTitle('Restaurant ordering — Opentap')
  await screenshot(page, 'page-title-landing.png')

  await page.getByLabel('Restaurant link or slug').fill('demo-bar')
  await page.getByRole('button', { name: 'Open menu' }).click()
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page).toHaveTitle('The Home Bar menu — Opentap')
  await screenshot(page, 'page-title-guest-menu.png')

  await page.goto('/b/does-not-exist')
  await expect(page.getByRole('heading', { name: 'Restaurant not found' })).toBeVisible()
  await expect(page).toHaveTitle('Restaurant not found — Opentap')
  await screenshot(page, 'page-title-bar-not-found.png')

  await page.addInitScript(() => {
    localStorage.setItem('homebar_guest_token', 'demo-guest-token')
  })
  await page.goto('/b/demo-bar/orders')
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  await expect(page).toHaveTitle('Your orders — Opentap')
  await screenshot(page, 'page-title-guest-orders.png')

  await page.goto('/this-page-does-not-exist')
  await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible()
  await expect(page).toHaveTitle('Page not found — Opentap')
  await screenshot(page, 'page-title-page-not-found.png')
})

test('staff pages have descriptive titles', async ({ context, page }) => {
  await page.goto('/staff')
  await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()
  await expect(page).toHaveTitle('Staff sign in — Opentap')
  await screenshot(page, 'page-title-staff-login.png')

  await signInAsDemoStaff(context)
  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
  await expect(page).toHaveTitle('Order queue — Opentap')
  await screenshot(page, 'page-title-staff-queue.png')

  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  await expect(page).toHaveTitle('Menu manager — Opentap')
  await screenshot(page, 'page-title-menu-manager.png')
})

test('admin pages have descriptive titles', async ({ context, page }) => {
  await page.goto('/login')
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()
  await expect(page).toHaveTitle('Log in — Opentap')
  await screenshot(page, 'page-title-admin-login.png')

  await page.goto('/signup')
  await expect(page.getByRole('heading', { name: 'Create your restaurant' })).toBeVisible()
  await expect(page).toHaveTitle('Create your restaurant — Opentap')
  await screenshot(page, 'page-title-admin-signup.png')

  await signInAsDemoAdmin(context)
  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page).toHaveTitle('Admin — Opentap')
  await screenshot(page, 'page-title-admin-dashboard.png')

  await page.goto('/admin/settings')
  await expect(page.getByRole('heading', { name: 'Restaurant settings' })).toBeVisible()
  await expect(page).toHaveTitle('Restaurant settings — Opentap')
  await screenshot(page, 'page-title-admin-settings.png')

  await page.goto('/admin/orders')
  await expect(page.getByRole('heading', { name: 'Order history' })).toBeVisible()
  await expect(page).toHaveTitle('Order history — Opentap')
  await screenshot(page, 'page-title-admin-orders.png')

  await page.goto('/admin/shift-codes')
  await expect(page.getByRole('heading', { name: 'Shift codes' })).toBeVisible()
  await expect(page).toHaveTitle('Shift codes — Opentap')
  await screenshot(page, 'page-title-admin-shift-codes.png')
})
