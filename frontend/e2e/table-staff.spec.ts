import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

type StaffTable = {
  id: string
  label: string
  session: { id: string; status: string; opened_at: string } | null
}

test('staff sees table labels, filters the queue, and closes a table session', async ({
  page,
}) => {
  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const walkupName = `Table Filter Walkup ${suffix}`

  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  const created = await page.request.post('/api/staff/orders', {
    data: {
      guest_name: walkupName,
      items: [{ drink_id: 'drink-margarita', quantity: 1 }],
    },
  })
  expect(created.status()).toBe(201)
  const createdOrder = (await created.json()) as { id: string }

  try {
    await page.goto('/staff/queue')
    await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

    const tableCards = page
      .locator('.queue-card')
      .filter({ has: page.getByText('Table 1', { exact: true }) })
    await expect(tableCards).not.toHaveCount(0)
    const tableCard = tableCards.first()
    await expect(tableCard).toBeVisible()

    const walkupCard = page.locator('.queue-card').filter({ hasText: walkupName }).first()
    await expect(walkupCard).toBeVisible()
    await expect(walkupCard.getByText('Walk-up', { exact: true })).toBeVisible()
    await screenshot(page, 'table-staff-queue.png')

    const filter = page.getByLabel('Filter by table')
    await expect(filter).toBeVisible()
    await filter.selectOption({ label: 'Table 1' })
    await expect(tableCard).toBeVisible()
    await expect(page.locator('.queue-card').filter({ hasText: walkupName })).toHaveCount(0)
    await screenshot(page, 'table-staff-filtered-table.png')

    await filter.selectOption({ label: 'Walk-up / unassigned' })
    await expect(page.locator('.queue-card').filter({ hasText: walkupName })).toHaveCount(1)
    await expect(tableCards).toHaveCount(0)
    await screenshot(page, 'table-staff-filtered-walkup.png')

    await filter.selectOption('all')
    await expect(tableCard).toBeVisible()
    await expect(walkupCard).toBeVisible()

    await expect(
      page.getByRole('heading', { level: 2, name: 'Table sessions' }),
    ).toBeVisible()
    const closeTableOne = page.getByRole('button', { name: 'Close session for Table 1' })
    await expect(closeTableOne).toBeDisabled()
    const closeTableTwo = page.getByRole('button', { name: 'Close session for Table 2' })
    await expect(closeTableTwo).toBeEnabled()

    const tablesBefore = (await (await page.request.get('/api/staff/tables')).json()) as {
      tables: StaffTable[]
    }
    const sessionBefore = tablesBefore.tables.find((table) => table.id === 'table-demo-2')
      ?.session?.id
    expect(sessionBefore).toBeTruthy()

    page.once('dialog', (dialog) => {
      expect(dialog.message()).toBe('Close table session for Table 2?')
      void dialog.accept()
    })
    await closeTableTwo.click()
    await expect(page.getByRole('status')).toHaveText('Session closed for Table 2')
    await screenshot(page, 'table-staff-session-closed.png')

    const tablesAfter = (await (await page.request.get('/api/staff/tables')).json()) as {
      tables: StaffTable[]
    }
    const sessionAfter = tablesAfter.tables.find((table) => table.id === 'table-demo-2')
      ?.session
    expect(sessionAfter).toBeTruthy()
    expect(sessionAfter?.status).toBe('open')
    expect(sessionAfter?.id).not.toBe(sessionBefore)
  } finally {
    await page.request.patch(`/api/staff/orders/${createdOrder.id}`, {
      data: { status: 'cancelled' },
    })
  }
})
