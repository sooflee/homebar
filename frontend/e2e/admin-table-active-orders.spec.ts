import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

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

test('admin rotate and deactivate are blocked while a table has active orders', async ({
  context,
  page,
}) => {
  const suffix = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
  const signup = await context.request.post('/api/auth/signup', {
    data: {
      email: `active-orders-${suffix}@example.com`,
      password: 'password123',
      bar_name: `Active Orders Bar ${suffix}`,
      slug: `active-orders-${suffix}`,
    },
  })
  expect(signup.status()).toBe(201)

  const category = await context.request.post('/api/staff/menu/categories', {
    data: { name: 'Cocktails', sort_order: 0 },
  })
  expect(category.status()).toBe(201)
  const categoryId = ((await category.json()) as { category: { id: string } }).category.id
  const drink = await context.request.post('/api/staff/menu/drinks', {
    data: { name: 'Spritz', category_id: categoryId, price_cents: 1200 },
  })
  expect(drink.status()).toBe(201)
  const drinkId = ((await drink.json()) as { drink: { id: string } }).drink.id
  const tableResponse = await context.request.post('/api/admin/tables', {
    data: { label: '9' },
  })
  expect(tableResponse.status()).toBe(201)
  const table = ((await tableResponse.json()) as {
    table: { id: string; label: string; qr_token: string }
  }).table

  const orderResponse = await context.request.post(
    `/api/bars/_tables/${encodeURIComponent(table.qr_token)}/orders`,
    {
      data: {
        guest_token: `active-orders-guest-${suffix}`,
        guest_name: `Active Order Guest ${suffix}`,
        items: [{ drink_id: drinkId, quantity: 1 }],
      },
    },
  )
  expect(orderResponse.status()).toBe(201)

  await page.goto('/admin/tables')
  await expect(page.getByRole('heading', { name: 'Tables' })).toBeVisible()
  const list = page.getByRole('region', { name: 'Tables list' })
  const row = list.locator('.table-row').filter({ hasText: 'Table 9' })
  await expect(row).toContainText('Active')
  await expect(row).toContainText('QR ready')
  await expect(page.getByRole('img', { name: 'QR code for table 9' })).toBeVisible()
  const oldUrl = await page.locator('.table-qr-url').innerText()
  expect(oldUrl).toMatch(/\/t\/[A-Za-z0-9_-]+$/)
  const oldToken = oldUrl.split('/t/')[1]

  page.once('dialog', async (confirmation) => {
    expect(confirmation.message()).toBe(
      "Rotate the QR code for Table 9? Old printed codes will stop working immediately. Tables with active orders can't be rotated.",
    )
    await confirmation.accept()
  })
  await page.getByRole('button', { name: 'Rotate QR code for table 9' }).click()
  await expect(page.getByRole('alert')).toHaveText('Table has active orders')
  await expect(page.locator('.table-qr-url')).toHaveText(oldUrl)
  await expect(page.getByRole('img', { name: 'QR code for table 9' })).toBeVisible()
  expect((await context.request.get(`/api/bars/_tables/${oldToken}`)).status()).toBe(200)
  await screenshot(page, 'admin-table-rotate-blocked-active-orders.png')

  page.once('dialog', async (confirmation) => {
    expect(confirmation.message()).toBe(
      "Deactivate Table 9? Its QR code will stop working. Tables with active orders can't be deactivated.",
    )
    await confirmation.accept()
  })
  await page.getByRole('button', { name: 'Deactivate Table 9' }).click()
  await expect(page.getByRole('alert')).toHaveText('Table has active orders')
  await expect(row).toContainText('Active')
  await expect(row).toContainText('QR ready')
  await expect(page.locator('.table-qr-url')).toHaveText(oldUrl)
  await expect(page.getByRole('img', { name: 'QR code for table 9' })).toBeVisible()
  expect((await context.request.get(`/api/bars/_tables/${oldToken}`)).status()).toBe(200)
  await expectNoSeriousAxeViolations(page, 'admin table blocked by active orders')
  await screenshot(page, 'admin-table-deactivate-blocked-active-orders.png')
})
