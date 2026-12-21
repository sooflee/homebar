import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('staff works the order queue end to end and sees new orders via polling', async ({
  page,
}) => {
  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const guestAName = `Queue Guest A ${suffix}`
  const guestBName = `Queue Guest B ${suffix}`
  const guestCName = `Queue Guest C ${suffix}`

  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  const guestOrder = await page.request.post('/api/bars/demo-bar/orders', {
    data: {
      guest_token: `queue-e2e-a-${suffix}`,
      guest_name: guestAName,
      note: 'No ice',
      items: [{ drink_id: 'drink-negroni', quantity: 1, note: 'extra orange' }],
    },
  })
  expect(guestOrder.status()).toBe(201)

  const staffOrder = await page.request.post('/api/staff/orders', {
    data: {
      guest_name: guestBName,
      items: [{ drink_id: 'drink-margarita', quantity: 1 }],
    },
  })
  expect(staffOrder.status()).toBe(201)

  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

  const cardA = page.getByRole('listitem').filter({ hasText: guestAName }).last()
  await expect(cardA).toBeVisible()
  await expect(cardA).toContainText('1 × Negroni')
  await expect(cardA).toContainText('extra orange')
  await expect(cardA).toContainText('No ice')
  await expect(cardA.locator('.queue-status')).toHaveText('pending')
  await expect(cardA.getByRole('button', { name: 'Accept' })).toBeVisible()
  await expect(cardA.getByRole('button', { name: 'Cancel' })).toBeVisible()

  const cardB = page.getByRole('listitem').filter({ hasText: guestBName }).last()
  await expect(cardB).toBeVisible()
  await expect(cardB).toContainText('1 × Margarita')
  await expect(cardB.getByRole('button', { name: 'Accept' })).toBeVisible()
  await expect(cardB.getByRole('button', { name: 'Cancel' })).toBeVisible()
  await screenshot(page, 'staff-queue.png')

  await cardA.getByRole('button', { name: 'Accept' }).click()
  await expect(cardA.locator('.queue-status')).toHaveText('accepted')
  await expect(cardA.getByRole('button', { name: 'Start preparing' })).toBeVisible()
  await expect(cardA.getByRole('button', { name: 'Cancel' })).toBeVisible()

  await cardA.getByRole('button', { name: 'Start preparing' }).click()
  await expect(cardA.locator('.queue-status')).toHaveText('preparing')
  await expect(cardA.getByRole('button', { name: 'Mark ready' })).toBeVisible()

  await cardA.getByRole('button', { name: 'Mark ready' }).click()
  await expect(cardA.locator('.queue-status')).toHaveText('ready')
  await expect(cardA.getByRole('button', { name: 'Mark served' })).toBeVisible()
  await expect(cardA.getByRole('button', { name: 'Cancel' })).toHaveCount(0)
  await screenshot(page, 'staff-queue-advanced.png')

  await cardA.getByRole('button', { name: 'Mark served' }).click()
  await expect(page.getByRole('listitem').filter({ hasText: guestAName })).toHaveCount(0)

  await cardB.getByRole('button', { name: 'Cancel' }).click()
  await expect(page.getByRole('listitem').filter({ hasText: guestBName })).toHaveCount(0)

  const polledOrder = await page.request.post('/api/bars/demo-bar/orders', {
    data: {
      guest_token: `queue-e2e-c-${suffix}`,
      guest_name: guestCName,
      items: [{ drink_id: 'drink-negroni', quantity: 2 }],
    },
  })
  expect(polledOrder.status()).toBe(201)

  const cardC = page.getByRole('listitem').filter({ hasText: guestCName }).last()
  await expect(cardC).toBeVisible({ timeout: 10000 })
  await expect(cardC).toContainText('2 × Negroni')
  await screenshot(page, 'staff-queue-polled.png')
})

test('signed-out visitor sees a sign-in prompt on the queue page', async ({ page }) => {
  await page.goto('/staff/queue')

  await expect(page.getByRole('alert')).toHaveText('Not signed in')
  const link = page.getByRole('link', { name: 'Staff sign in' })
  await expect(link).toBeVisible()
  await expect(link).toHaveAttribute('href', '/staff')
  await screenshot(page, 'staff-queue-signed-out.png')
})
