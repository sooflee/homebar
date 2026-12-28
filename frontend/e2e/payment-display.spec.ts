import { expect, test } from '@playwright/test'

import { formatMoney, formatPaymentStatus } from '../src/money'
import { screenshot } from './helpers'

test('formatMoney formats integer cents and free prices', () => {
  expect(formatMoney(1250, 'USD')).toBe('$12.50')
  expect(formatMoney(0, 'USD')).toBe('Free')
  expect(formatMoney(600, 'USD')).toBe('$6.00')
  expect(formatMoney(1250, 'not-a-currency')).toBe('not-a-currency 12.50')
})

test('formatPaymentStatus maps every payment status to its human label', () => {
  expect(formatPaymentStatus('not_required')).toBe('Not required')
  expect(formatPaymentStatus('unpaid')).toBe('Unpaid')
  expect(formatPaymentStatus('paid')).toBe('Paid')
  expect(formatPaymentStatus('comped')).toBe('Comp')
  expect(formatPaymentStatus('void')).toBe('Void')
})

test('guest menu shows prices without a pay button while payments are disabled', async ({
  page,
}) => {
  await page.goto('/b/demo-bar')

  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()

  const negroni = page.getByRole('listitem').filter({ hasText: 'Negroni' })
  await expect(negroni).toContainText('$12.00')

  const water = page.getByRole('listitem').filter({ hasText: 'Sparkling Water' })
  await expect(water).toContainText('Free')

  const lager = page.getByRole('listitem').filter({ hasText: 'House Lager' })
  await expect(lager).toContainText('Sold out')

  await expect(page.getByRole('button', { name: /pay/i })).toHaveCount(0)

  await screenshot(page, 'guest-menu-no-pay.png')
})

test('payments flag off: guest order stays not_required with no pay controls or provider calls', async ({
  page,
  request,
}, testInfo) => {
  const baseURL = (testInfo.project.use.baseURL as string | undefined) ?? 'http://127.0.0.1:4173'
  const appOrigin = new URL(baseURL).origin
  const providerUrlPattern = /(stripe|paypal|square|checkout|webhook|payment)/i
  const sameOriginRequests: string[] = []
  const providerRequests: string[] = []

  page.on('request', (req) => {
    const url = req.url()
    let parsed: URL
    try {
      parsed = new URL(url)
    } catch {
      return
    }
    if (parsed.protocol !== 'http:' && parsed.protocol !== 'https:') {
      return
    }
    if (parsed.origin !== appOrigin || providerUrlPattern.test(url)) {
      providerRequests.push(url)
    } else {
      sameOriginRequests.push(url)
    }
  })

  const menuResponse = await request.get('/api/bars/demo-bar')
  expect(menuResponse.ok()).toBeTruthy()
  const menuData = await menuResponse.json()
  expect(menuData.bar.payments_enabled).toBe(false)

  const suffix = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
  const guestName = `Flag Off ${suffix}`

  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByRole('button', { name: /pay|checkout/i })).toHaveCount(0)

  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await page.getByRole('button', { name: 'Cart (1)' }).click()
  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('button', { name: /pay|checkout/i })).toHaveCount(0)
  await dialog.getByLabel('Name (optional)').fill(guestName)
  await screenshot(page, 'payments-flag-off-cart.png')

  await dialog.getByRole('button', { name: 'Place order' }).click()
  const success = page.getByRole('status', { name: 'Order confirmation' })
  await expect(success.getByRole('heading', { name: 'Order placed' })).toBeVisible()
  await expect(success).toContainText('Total: $12.00')
  await screenshot(page, 'payments-flag-off-order-placed.png')

  const token = await page.evaluate(() => localStorage.getItem('homebar_guest_token'))
  expect(token).toBeTruthy()
  const ordersResponse = await request.get(
    `/api/bars/demo-bar/orders?guest_token=${encodeURIComponent(token ?? '')}`,
  )
  expect(ordersResponse.ok()).toBeTruthy()
  const ordersData = await ordersResponse.json()
  const order = ordersData.orders.find(
    (candidate: { guest_name: string }) => candidate.guest_name === guestName,
  )
  expect(order).toBeTruthy()
  expect(order).toMatchObject({
    status: 'pending',
    payment_status: 'not_required',
    total_cents: 1200,
  })

  await page.goto('/b/demo-bar/orders')
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  const orderCard = page.locator('.order-card').filter({ hasText: guestName })
  await expect(orderCard.locator('.order-status-badge')).toHaveText('Pending')
  await expect(page.getByRole('button', { name: /pay|checkout/i })).toHaveCount(0)
  await screenshot(page, 'payments-flag-off-my-orders.png')

  expect(providerRequests).toEqual([])
  expect(sameOriginRequests.length).toBeGreaterThan(0)
})
