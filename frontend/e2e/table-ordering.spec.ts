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

test('guest scans a table QR, orders, and tracks the table order', async ({ page }) => {
  await page.goto('/t/demo-table-token')

  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByText('Table 4')).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'table menu')
  await screenshot(page, 'table-menu.png')

  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await page.getByRole('button', { name: 'Add Margarita' }).click()
  await page.getByRole('button', { name: 'Cart (2)' }).click()

  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()
  await expect(dialog).toContainText('$23.00')
  await page.getByLabel('Name (optional)').fill('Alex')
  await screenshot(page, 'table-cart.png')

  await page.getByRole('button', { name: 'Place order' }).click()

  const success = page.getByRole('status', { name: 'Order confirmation' })
  await expect(success).toBeVisible()
  await expect(success.getByRole('heading', { name: 'Order placed' })).toBeVisible()
  await expect(success).toContainText('Table 4')
  await expect(success).toContainText('Status: Pending')
  await expect(success).toContainText('Total: $23.00')
  await expect(success).toContainText('Guest: Alex')
  await expect(success).toContainText('1 × Negroni')
  await expect(success).toContainText('1 × Margarita')

  const token = await page.evaluate(() => localStorage.getItem('homebar_guest_token'))
  expect(token).toBeTruthy()
  await screenshot(page, 'table-order-success.png')

  const track = success.getByRole('link', { name: 'Track order' })
  await expect(track).toHaveAttribute('href', '/t/demo-table-token/orders')
  await track.click()

  await expect(page).toHaveURL(/\/t\/demo-table-token\/orders$/)
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  await expect(page.locator('.orders-table')).toHaveText('Table 4')
  const newOrderCard = page.locator('.order-card').first()
  await expect(newOrderCard).toContainText('Table 4')
  await expect(newOrderCard.locator('.order-status-badge')).toHaveText('Pending')
  await expect(newOrderCard).toContainText('Negroni')
  await expectNoSeriousAxeViolations(page, 'table orders page')
  await screenshot(page, 'table-order-tracked.png')
})

test('invalid and inactive table QR show unavailable state with recovery link', async ({
  page,
}) => {
  await page.goto('/t/not-a-real-table-token')
  await expect(page.getByRole('heading', { name: 'Table unavailable' })).toBeVisible()
  await expect(page.getByText(/invalid or no longer active/)).toBeVisible()
  await expect(page.getByRole('link', { name: 'Back to Opentap' })).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'table unavailable state')
  await screenshot(page, 'table-unavailable-invalid.png')

  await page.goto('/t/demo-table-inactive-token')
  await expect(page.getByRole('heading', { name: 'Table unavailable' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Back to Opentap' })).toBeVisible()
  await screenshot(page, 'table-unavailable-inactive.png')
})

test('table menu shows a polite empty state when there are no drinks', async ({ page }) => {
  await page.route('**/api/bars/_tables/demo-table-token', async (route) => {
    const response = await route.fetch()
    const body = (await response.json()) as { categories: unknown[]; drinks: unknown[] }
    body.categories = []
    body.drinks = []
    await route.fulfill({ response, json: body })
  })

  await page.goto('/t/demo-table-token')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByText('Table 4')).toBeVisible()
  await expect(page.getByText('No drinks on the menu yet — check back soon.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Cart', exact: true })).toHaveCount(0)
  await screenshot(page, 'table-menu-empty.png')
})

test('table menu shows an error state and recovers on retry', async ({ page }) => {
  let fail = true
  await page.route('**/api/bars/_tables/demo-table-token', async (route) => {
    if (fail) {
      await route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'Server error' }),
      })
      return
    }
    await route.continue()
  })

  await page.goto('/t/demo-table-token')
  await expect(page.getByRole('heading', { name: 'Could not load menu' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Back to Opentap' })).toBeVisible()
  await screenshot(page, 'table-menu-error.png')

  fail = false
  await page.getByRole('button', { name: 'Retry' }).click()
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByText('Table 4')).toBeVisible()
  await screenshot(page, 'table-menu-retry.png')
})
