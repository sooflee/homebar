import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test.use({ viewport: { width: 768, height: 1024 } })

test('stale open orders are flagged and sorted after fresh orders', async ({ page }) => {
  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const freshName = `Fresh Walk-up ${suffix}`
  const staleName = `Stale Guest ${suffix}`
  const staleCreatedAt = new Date(Date.now() - 8 * 24 * 60 * 60 * 1000).toISOString()

  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  const created = await page.request.post('/api/staff/orders', {
    data: {
      guest_name: freshName,
      items: [{ drink_id: 'drink-margarita', quantity: 1 }],
    },
  })
  expect(created.status()).toBe(201)
  const createdOrder = (await created.json()) as { id: string }

  await page.route('**/api/staff/orders', async (route) => {
    if (route.request().method() !== 'GET') {
      await route.continue()
      return
    }
    const response = await route.fetch()
    const body = (await response.json()) as { orders: Array<Record<string, unknown>> }
    body.orders.push({
      id: `order-stale-${suffix}`,
      guest_name: staleName,
      status: 'pending',
      payment_status: 'not_required',
      total_cents: 900,
      currency: 'USD',
      price_exponent_mode: 'legacy_100',
      note: '',
      created_at: staleCreatedAt,
      updated_at: staleCreatedAt,
      items: [
        {
          id: `item-stale-${suffix}`,
          drink_id: 'drink-red-wine',
          drink_name: 'Red Wine',
          unit_price_cents: 900,
          quantity: 1,
          note: '',
        },
      ],
    })
    await route.fulfill({ response, json: body })
  })

  try {
    await page.goto('/staff/queue')
    await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

    const cards = page.locator('.queue-card')
    const freshCard = cards.filter({ hasText: freshName })
    const staleCard = cards.filter({ hasText: staleName })
    await expect(freshCard).toBeVisible()
    await expect(staleCard).toBeVisible()

    const cardTexts = await cards.allTextContents()
    const freshIndex = cardTexts.findIndex((text) => text.includes(freshName))
    const staleIndex = cardTexts.findIndex((text) => text.includes(staleName))
    expect(freshIndex).toBeGreaterThanOrEqual(0)
    expect(staleIndex).toBeGreaterThan(freshIndex)
    expect(staleIndex).toBe(cardTexts.length - 1)

    await expect(staleCard).toHaveAttribute('data-stale', 'true')
    await expect(staleCard).toHaveClass(/queue-card-stale/)
    await expect(staleCard.locator('.queue-stale-badge')).toHaveText(/^Stale · \d+d old$/)
    await expect(staleCard.getByRole('button', { name: 'Accept' })).toBeVisible()
    await expect(staleCard.getByRole('button', { name: 'Cancel' })).toBeVisible()

    const freshCards = cards.filter({ hasNotText: staleName })
    const freshCount = await freshCards.count()
    expect(freshCount).toBeGreaterThan(0)
    for (let index = 0; index < freshCount; index += 1) {
      await expect(freshCards.nth(index).locator('.queue-stale-badge')).toHaveCount(0)
    }

    await screenshot(page, 'staff-queue-stale-order.png')
  } finally {
    await page.request.patch(`/api/staff/orders/${createdOrder.id}`, {
      data: { status: 'cancelled' },
    })
  }
})
