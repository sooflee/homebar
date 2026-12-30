import { expect, test, type Page } from '@playwright/test'

import { screenshot } from './helpers'

test.use({ timezoneId: 'UTC' })

async function loginHistoryHost(page: Page): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Email').fill('history-host@example.com')
  await page.getByLabel('Password').fill('history-password-123')
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/admin$/)
}

test('host searches order history by guest name, combines filters, paginates, and sees empty state', async ({
  page,
}) => {
  await loginHistoryHost(page)

  await page.getByRole('link', { name: 'Order history' }).click()
  await expect(page.getByRole('heading', { name: 'Order history' })).toBeVisible()
  await expect(page.getByText('History Bar')).toBeVisible()
  await expect(page.getByText('Showing 20 of 24 orders')).toBeVisible()

  const search = page.getByLabel('Guest name')
  await expect(search).toBeVisible()
  await expect(search).toHaveValue('')

  const list = page.getByRole('list', { name: 'Orders' })
  const rows = list.locator(':scope > li')

  await search.fill('ALEX')
  await expect(page.getByText('Showing 2 of 2 orders')).toBeVisible()
  await expect(rows).toHaveCount(2)
  await expect(list).toContainText('Alex')
  await expect(list).not.toContainText('Sam')
  await expect(list).not.toContainText('History Guest')
  await screenshot(page, 'admin-orders-search-filtered.png')

  await page.getByLabel('Status').selectOption('served')
  await expect(page.getByText('Showing 1 of 1 orders')).toBeVisible()
  await expect(rows).toHaveCount(1)
  await expect(rows.nth(0)).toContainText('Alex')
  await expect(rows.nth(0)).toContainText('Table 7')
  await expect(rows.nth(0)).toContainText('Served')
  await screenshot(page, 'admin-orders-search-combined.png')

  await page.getByLabel('Status').selectOption('')
  await search.fill('history guest')
  await expect(page.getByText('Showing 20 of 21 orders')).toBeVisible()
  await page.getByRole('button', { name: 'Load more' }).click()
  await expect(page.getByText('Showing 21 of 21 orders')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Load more' })).toHaveCount(0)
  await screenshot(page, 'admin-orders-search-load-more.png')

  await search.fill('nobody')
  await expect(page.getByText('No orders match this search.')).toBeVisible()
  await expect(page.getByText('Showing 0 of 0 orders')).toBeVisible()
  await expect(page.getByRole('list', { name: 'Orders' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Load more' })).toHaveCount(0)
  await screenshot(page, 'admin-orders-search-empty.png')

  await search.fill('')
  await expect(page.getByText('Showing 20 of 24 orders')).toBeVisible()
  await expect(page.getByRole('list', { name: 'Orders' })).toBeVisible()
  await expect(page.getByText('No orders match this search.')).toHaveCount(0)
})
