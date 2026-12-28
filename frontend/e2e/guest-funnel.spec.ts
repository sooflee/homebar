import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('guest funnel events are captured across menu, cart, order, and My orders', async ({
  page,
}) => {
  const funnelRequests: { body: Record<string, unknown> }[] = []
  page.on('request', (request) => {
    if (
      request.url().endsWith('/api/bars/funnel-events') &&
      request.method() === 'POST'
    ) {
      funnelRequests.push({ body: request.postDataJSON() as Record<string, unknown> })
    }
  })

  const waitForFunnel = () =>
    page.waitForResponse(
      (res) =>
        res.url().endsWith('/api/bars/funnel-events') && res.request().method() === 'POST',
    )

  const [menuResponse] = await Promise.all([waitForFunnel(), page.goto('/b/demo-bar')])
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  expect(menuResponse.status()).toBe(202)
  expect(menuResponse.request().postDataJSON()).toEqual({
    event: 'menu_viewed',
    bar_slug: 'demo-bar',
  })

  await page.getByRole('button', { name: 'Add Negroni' }).click()
  const [cartResponse] = await Promise.all([
    waitForFunnel(),
    page.getByRole('button', { name: 'Cart (1)' }).click(),
  ])
  expect(cartResponse.status()).toBe(202)
  expect(cartResponse.request().postDataJSON()).toEqual({
    event: 'cart_opened',
    bar_slug: 'demo-bar',
  })
  await expect(page.getByRole('dialog', { name: 'Your cart' })).toBeVisible()
  await screenshot(page, 'guest-funnel-cart.png')

  const [orderResponse] = await Promise.all([
    waitForFunnel(),
    page.getByRole('button', { name: 'Place order' }).click(),
  ])
  const success = page.getByRole('status', { name: 'Order confirmation' })
  await expect(success).toContainText('Order placed')
  expect(orderResponse.status()).toBe(202)
  expect(orderResponse.request().postDataJSON()).toEqual({
    event: 'order_placed',
    bar_slug: 'demo-bar',
  })
  await screenshot(page, 'guest-funnel-order-success.png')

  const [ordersResponse] = await Promise.all([
    waitForFunnel(),
    page.getByRole('link', { name: 'My orders' }).click(),
  ])
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  expect(ordersResponse.status()).toBe(202)
  expect(ordersResponse.request().postDataJSON()).toEqual({
    event: 'orders_viewed',
    bar_slug: 'demo-bar',
  })
  await screenshot(page, 'guest-funnel-orders.png')

  const token = await page.evaluate(() => localStorage.getItem('homebar_guest_token'))
  expect(token).toBeTruthy()
  await expect.poll(() => funnelRequests.length).toBe(4)
  for (const request of funnelRequests) {
    expect(Object.keys(request.body).sort()).toEqual(['bar_slug', 'event'])
    expect('guest_token' in request.body).toBe(false)
    expect(JSON.stringify(request.body)).not.toContain(String(token))
  }
})
