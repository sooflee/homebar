import { expect, test, type BrowserContext } from '@playwright/test'

import { screenshot } from './helpers'

test.use({ timezoneId: 'UTC' })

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

test('shift code expiry shows an explicit placeholder, creates a Never-expiring code, and rejects bad formats', async ({
  context,
  page,
}) => {
  await signupAdmin(context)
  await page.goto('/admin/shift-codes')
  await expect(page.getByRole('heading', { name: 'Shift codes' })).toBeVisible()

  const expires = page.getByLabel('Expires at (optional)', { exact: true })
  await expect(expires).toHaveAttribute('type', 'text')
  await expect(expires).toHaveAttribute('placeholder', 'YYYY-MM-DD HH:MM')
  await expect(expires).toHaveValue('')
  await expect(
    page.getByText('Leave blank for no expiry. Use YYYY-MM-DD HH:MM in your local time.'),
  ).toBeVisible()
  await screenshot(page, 'admin-shift-codes-expiry-placeholder.png')

  await page.getByLabel('Label').fill('Placeholder check')
  await page.getByRole('button', { name: 'Create code' }).click()
  const row = page.getByRole('listitem').filter({ hasText: 'Placeholder check' })
  await expect(row).toContainText('Never')
  await expect(expires).toHaveValue('')
  await screenshot(page, 'admin-shift-codes-expiry-never-created.png')

  const panel = page.getByRole('region', { name: 'New shift code' })
  const previousCode = (await panel.locator('code').textContent())?.trim() ?? ''
  await page.getByLabel('Label').fill('Bad expiry')
  await expires.fill('tomorrow')
  await page.getByRole('button', { name: 'Create code' }).click()

  await expect(page.getByRole('alert')).toHaveText(
    'Expires at must use YYYY-MM-DD HH:MM format.',
  )
  await expect(panel).toHaveCount(1)
  expect((await panel.locator('code').textContent())?.trim() ?? '').toBe(previousCode)
  await expect(page.getByRole('listitem').filter({ hasText: 'Bad expiry' })).toHaveCount(0)
  await screenshot(page, 'admin-shift-codes-expiry-format-error.png')
})

test('order history date filters show explicit placeholders and reject malformed dates', async ({
  page,
}) => {
  await page.goto('/login')
  await page.getByLabel('Email').fill('history-host@example.com')
  await page.getByLabel('Password').fill('history-password-123')
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/admin$/)
  await page.goto('/admin/orders')
  await expect(page.getByRole('heading', { name: 'Order history' })).toBeVisible()
  await expect(page.getByText('Showing 20 of 24 orders')).toBeVisible()

  const from = page.getByLabel('From', { exact: true })
  const to = page.getByLabel('To', { exact: true })
  for (const input of [from, to]) {
    await expect(input).toHaveAttribute('type', 'text')
    await expect(input).toHaveAttribute('placeholder', 'YYYY-MM-DD')
    await expect(input).toHaveValue('')
  }
  await screenshot(page, 'admin-orders-date-placeholders.png')

  await from.fill('2026-12-01')
  await to.fill('2026-12-01')
  await expect(page.getByText('Showing 20 of 21 orders')).toBeVisible()
  await screenshot(page, 'admin-orders-date-text-filtered.png')

  await from.fill('12/01/2026')
  await expect(page.getByRole('alert')).toHaveText('Dates must use YYYY-MM-DD format.')
  await expect(page.getByRole('list', { name: 'Orders' })).toHaveCount(0)
  await screenshot(page, 'admin-orders-date-format-error.png')

  await page.getByRole('button', { name: 'Clear dates' }).click()
  await expect(from).toHaveValue('')
  await expect(to).toHaveValue('')
  await expect(page.getByRole('alert')).toHaveCount(0)
  await expect(page.getByText('Showing 20 of 24 orders')).toBeVisible()
})
