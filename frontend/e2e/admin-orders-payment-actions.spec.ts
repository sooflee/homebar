import { expect, test } from '@playwright/test'

import { loginHistoryHost, screenshot } from './helpers'

test.use({ timezoneId: 'UTC' })

test('host sees comp and void reasons with actor and time in order history', async ({
  page,
}) => {
  await loginHistoryHost(page)
  await page.getByRole('link', { name: 'Order history' }).click()
  await expect(page.getByRole('heading', { name: 'Order history' })).toBeVisible()
  await expect(page.getByText('Showing 20 of 24 orders')).toBeVisible()

  const list = page.getByRole('list', { name: 'Orders' })
  const rows = list.locator(':scope > li')

  const compRow = rows.filter({ hasText: 'History Guest 21' })
  await expect(compRow).toHaveCount(1)
  await compRow.locator('summary').click()
  await expect(compRow.getByText('Comp reason: Spilled drink — remade')).toBeVisible()
  const compMeta = compRow.locator('.order-action-meta')
  await expect(compMeta).toContainText('Comped by bartender')
  await expect(compMeta.locator('time')).toHaveAttribute('dateTime', '2026-12-01T00:30:00Z')
  await screenshot(page, 'admin-orders-comp-reason.png')

  const voidRow = rows.filter({ hasText: 'History Guest 20' })
  await expect(voidRow).toHaveCount(1)
  await voidRow.locator('summary').click()
  await expect(voidRow.getByText('Void reason: Guest left before paying')).toBeVisible()
  const voidMeta = voidRow.locator('.order-action-meta')
  await expect(voidMeta).toContainText('Voided by server')
  await expect(voidMeta.locator('time')).toHaveAttribute('dateTime', '2026-12-01T00:31:00Z')
  await screenshot(page, 'admin-orders-void-reason.png')

  const plainRow = rows.filter({ hasText: 'Sam' })
  await expect(plainRow).toHaveCount(1)
  await plainRow.locator('summary').click()
  await expect(plainRow.locator('.order-action-meta')).toHaveCount(0)
  await expect(plainRow.locator('.order-action-reason')).toHaveCount(0)
  await expect(plainRow).not.toContainText(/reason:/i)
})
