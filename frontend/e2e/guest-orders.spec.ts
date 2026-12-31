import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

const DEMO_TOKEN_SCRIPT = () => {
  localStorage.setItem('homebar_guest_token', 'demo-guest-token')
}

const FRESH_TOKEN_SCRIPT = () => {
  localStorage.setItem('homebar_guest_token', 'fresh-guest-token')
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
}

test('guest follows their orders from the menu and sees status states', async ({ page }) => {
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar')

  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await page.getByRole('link', { name: 'My orders' }).click()

  await expect(page).toHaveURL('/b/demo-bar/orders')
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()

  const preparingCard = page.locator('.order-card').filter({ hasText: 'Negroni' })
  await expect(preparingCard).toBeVisible()
  await expect(preparingCard.locator('.order-card-header')).toContainText('Alex')
  await expect(preparingCard.locator('.order-status-badge')).toHaveText('Preparing')
  await expect(preparingCard).toContainText('Negroni × 1')
  await expect(preparingCard).toContainText('Margarita × 1')
  await expect(preparingCard.locator('.order-item-note')).toHaveText('Note: extra orange')
  await expect(preparingCard.locator('.order-note')).toHaveText('Note: No ice please')
  await expect(preparingCard.locator('.order-total')).toHaveText('Total: $23.00')
  const preparingHistory = preparingCard.locator('.order-history-entry')
  await expect(preparingHistory).toHaveCount(3)
  await expect(preparingCard.locator('.order-history')).toContainText('Accepted')
  await expect(preparingCard.locator('.order-history-actor')).toHaveText([
    'Placed by you',
    'Updated by staff',
    'Updated by staff',
  ])
  const actorTexts = await preparingCard.locator('.order-history-actor').allTextContents()
  expect(actorTexts).not.toContain('guest')
  expect(actorTexts).not.toContain('staff')
  await expect(preparingCard.locator('time')).toHaveCount(3)

  const servedCard = page.locator('.order-card').filter({ hasText: 'Sparkling Water' })
  await expect(servedCard).toBeVisible()
  await expect(servedCard.locator('.order-status-badge')).toHaveText('Served')
  await expect(servedCard).toContainText('Sparkling Water × 2')
  await expect(servedCard.locator('.order-total')).toHaveText('Total: Free')
  await expect(servedCard.locator('.order-history-entry')).toHaveCount(5)

  await expect(page.getByText('Red Wine')).toHaveCount(0)
  await screenshot(page, 'guest-orders-status.png')
  await screenshot(page, 'guest-orders-free-total.png')
})

test('guest order total and item rows keep guest styles', async ({ page }) => {
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar/orders')

  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  const card = page.locator('.order-card').filter({ hasText: 'Negroni' })
  await expect(card).toBeVisible()

  await expect(card.locator('.order-total')).toHaveText('Total: $23.00')
  const totalStyles = await card.locator('.order-total').evaluate((el) => {
    const style = getComputedStyle(el)
    return { borderTopWidth: style.borderTopWidth, paddingTop: style.paddingTop }
  })
  expect(totalStyles.borderTopWidth).toBe('1px')
  expect(totalStyles.paddingTop).toBe('8px')

  const itemStyles = await card.locator('.order-item').first().evaluate((el) => {
    const style = getComputedStyle(el)
    return { flexDirection: style.flexDirection }
  })
  expect(itemStyles.flexDirection).toBe('column')

  const lineStyles = await card.locator('.order-item-line').first().evaluate((el) => {
    const style = getComputedStyle(el)
    return { flexDirection: style.flexDirection }
  })
  expect(lineStyles.flexDirection).toBe('row')
  await screenshot(page, 'guest-orders-total-styles.png')
})

test('shows the auto-update helper while an order is active', async ({ page }) => {
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar/orders')

  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  await expect(
    page.getByText('Status updates automatically while this page is open'),
  ).toBeVisible()
  await screenshot(page, 'guest-orders-auto-update-helper.png')
})

test('hides the auto-update helper once all orders are served', async ({ page }) => {
  let firstCallAt: number | undefined
  await page.route(/\/api\/bars\/demo-bar\/orders\?guest_token=/, async (route) => {
    firstCallAt ??= Date.now()
    const status = Date.now() - firstCallAt < 1500 ? 'preparing' : 'served'
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        orders: [
          {
            id: 'order-poll',
            guest_name: 'Alex',
            status,
            payment_status: 'not_required',
            total_cents: 1200,
            note: '',
            created_at: '2026-12-21T00:10:00Z',
            updated_at: '2026-12-21T00:14:00Z',
            items: [
              {
                id: 'item-poll',
                drink_id: 'drink-negroni',
                drink_name: 'Negroni',
                unit_price_cents: 1200,
                quantity: 1,
                note: '',
              },
            ],
            status_history: [],
          },
        ],
      }),
    })
  })
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar/orders')

  const helper = page.getByText('Status updates automatically while this page is open')
  await expect(page.locator('.order-status-badge')).toHaveText('Preparing')
  await expect(helper).toBeVisible()
  await expect(page.locator('.order-status-badge')).toHaveText('Served', {
    timeout: 10_000,
  })
  await expect(helper).toHaveCount(0)
  await screenshot(page, 'guest-orders-auto-update-complete.png')
})

test('order status updates while polling an active order', async ({ page }) => {
  let calls = 0
  let firstCallAt: number | undefined
  await page.route(/\/api\/bars\/demo-bar\/orders\?guest_token=/, async (route) => {
    calls += 1
    // React StrictMode double-invokes effects in dev, so the initial mount can issue two
    // requests before the first poll; keep the first response window "preparing" and let
    // the 3s poll return "ready".
    firstCallAt ??= Date.now()
    const status = Date.now() - firstCallAt < 1500 ? 'preparing' : 'ready'
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        orders: [
          {
            id: 'order-poll',
            guest_name: 'Alex',
            status,
            payment_status: 'not_required',
            total_cents: 1200,
            note: '',
            created_at: '2026-12-21T00:10:00Z',
            updated_at: '2026-12-21T00:14:00Z',
            items: [
              {
                id: 'item-poll',
                drink_id: 'drink-negroni',
                drink_name: 'Negroni',
                unit_price_cents: 1200,
                quantity: 1,
                note: '',
              },
            ],
            status_history: [
              {
                id: 'event-pending',
                status: 'pending',
                actor_role: 'guest',
                created_at: '2026-12-21T00:10:00Z',
              },
              {
                id: 'event-preparing',
                status: 'preparing',
                actor_role: 'staff',
                created_at: '2026-12-21T00:14:00Z',
              },
            ],
          },
        ],
      }),
    })
  })
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar/orders')

  await expect(page.locator('.order-status-badge')).toHaveText('Preparing')
  await expect(page.locator('.order-status-badge')).toHaveText('Ready', { timeout: 10_000 })
  expect(calls).toBeGreaterThanOrEqual(2)
  await screenshot(page, 'guest-orders-ready.png')
})

test('announces polled order status changes', async ({ page }) => {
  let firstCallAt: number | undefined
  await page.route(/\/api\/bars\/demo-bar\/orders\?guest_token=/, async (route) => {
    firstCallAt ??= Date.now()
    const status = Date.now() - firstCallAt < 1500 ? 'preparing' : 'ready'
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        orders: [
          {
            id: 'order-poll',
            guest_name: 'Alex',
            status,
            payment_status: 'not_required',
            total_cents: 1200,
            note: '',
            created_at: '2026-12-21T00:10:00Z',
            updated_at: '2026-12-21T00:14:00Z',
            items: [
              {
                id: 'item-poll',
                drink_id: 'drink-negroni',
                drink_name: 'Negroni',
                unit_price_cents: 1200,
                quantity: 1,
                note: '',
              },
            ],
            status_history: [],
          },
        ],
      }),
    })
  })
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar/orders')

  const liveRegion = page.getByRole('status', { name: 'Order status updates' })
  await expect(page.locator('.order-status-badge')).toHaveText('Preparing')
  await expect(liveRegion).toBeAttached()
  await expect(liveRegion).toHaveText('')
  await expect(page.locator('.order-status-badge')).toHaveText('Ready', { timeout: 10_000 })
  await expect(liveRegion).toHaveText('Order for Alex (Negroni × 1): Ready')
  await screenshot(page, 'guest-orders-status-announcement.png')
})

test('guest with no orders sees the empty state and a way back to the menu', async ({
  page,
}) => {
  await page.addInitScript(FRESH_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar/orders')

  await expect(page.getByText('No orders yet')).toBeVisible()
  await expect(
    page.getByText('Status updates automatically while this page is open'),
  ).toHaveCount(0)
  const backLink = page.getByRole('link', { name: 'Back to menu' })
  await expect(backLink).toBeVisible()
  await expect(backLink).toHaveAttribute('href', '/b/demo-bar')
  await screenshot(page, 'guest-orders-empty.png')
  await backLink.click()
  await expect(page).toHaveURL('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
})

test('guest recovers from an orders load error with Retry', async ({ page }) => {
  let failLoads = true
  await page.route(/\/api\/bars\/demo-bar\/orders\?guest_token=/, (route) => {
    if (failLoads) {
      return route.abort()
    }
    return route.continue()
  })
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar/orders')

  await expect(page.getByRole('heading', { name: 'Could not load orders' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Back to Opentap' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible()
  await screenshot(page, 'guest-orders-retry-error.png')

  failLoads = false
  await page.getByRole('button', { name: 'Retry' }).click()

  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  await expect(
    page.locator('.order-card').filter({ hasText: 'Alex' }).first(),
  ).toBeVisible()
  await screenshot(page, 'guest-orders-retry-recovered.png')
})

test('unknown bar shows not found on the orders page', async ({ page }) => {
  await page.goto('/b/does-not-exist/orders')

  await expect(page.getByRole('heading', { name: 'Restaurant not found' })).toBeVisible()
  await expect(page.locator('main p')).toHaveText(
    "We couldn't find a restaurant at this link. Check the link for typos, or use Back to Opentap.",
  )
  const backLink = page.getByRole('link', { name: 'Back to Opentap' })
  await expect(backLink).toBeVisible()
  await expect(backLink).toHaveAttribute('href', '/')
  await screenshot(page, 'guest-orders-not-found.png')
})

test('guest repeats an available order from My orders without auto-submitting', async ({
  page,
}) => {
  const orderPosts: string[] = []
  page.on('request', (request) => {
    if (
      request.method() === 'POST' &&
      new URL(request.url()).pathname === '/api/bars/demo-bar/orders'
    ) {
      orderPosts.push(request.url())
    }
  })
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar/orders')

  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  const orderCards = page.locator('.order-card')
  await expect(orderCards).toHaveCount(3)
  for (const card of await orderCards.all()) {
    const link = card.getByRole('link', { name: /^Order again: / })
    await expect(link).toBeVisible()
    const href = await link.getAttribute('href')
    expect(href).toMatch(/^\/b\/demo-bar\?reorder=/)
    expect(href).not.toContain('guest_token')
  }
  await screenshot(page, 'guest-orders-reorder-link.png')

  const preparingCard = page.locator('.order-card').filter({ hasText: 'Negroni' })
  const orderAgain = preparingCard.getByRole('link', {
    name: /^Order again: Order for Alex \(Negroni × 1, Margarita × 1\) placed /,
  })
  await expect(orderAgain).toHaveAttribute('href', '/b/demo-bar?reorder=order-preparing')
  await orderAgain.click()

  await expect(page).toHaveURL(/\/b\/demo-bar$/)
  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()
  await expect(dialog.locator('.cart-line')).toHaveCount(2)
  await expect(dialog).toContainText('Negroni')
  await expect(dialog).toContainText('Margarita')
  await expect(dialog.locator('.cart-qty')).toHaveText(['1', '1'])
  await expect(dialog).toContainText('$23.00')
  await expect(page.getByRole('button', { name: 'Cart (2)' })).toBeVisible()
  expect(orderPosts).toEqual([])
  await screenshot(page, 'guest-reorder-cart.png')
})

test('repeated Order again links have distinct accessible names', async ({ page }) => {
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar/orders')
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()

  const expectedOrders = [
    { items: 'Negroni × 1, Margarita × 1', id: 'order-preparing' },
    { items: 'Sparkling Water × 2', id: 'order-served' },
    { items: 'Old Fashioned × 2, House Lager × 1', id: 'order-mixed' },
  ]
  const labels: string[] = []
  for (const order of expectedOrders) {
    const link = page.locator(`.order-again-link[href="/b/demo-bar?reorder=${order.id}"]`)
    await expect(link).toBeVisible()
    await expect(link).toHaveText('Order again')
    await expect(link).toHaveAccessibleName(
      new RegExp(`^Order again: Order for Alex \\(${escapeRegExp(order.items)}\\) placed `),
    )
    labels.push((await link.getAttribute('aria-label')) ?? '')
  }
  expect(new Set(labels).size).toBe(3)
  await screenshot(page, 'guest-orders-distinct-reorder-labels.png')
})

test.describe('My orders mobile header', () => {
  test.use({ viewport: { width: 390, height: 844 } })

  test('My orders header stacks cleanly on phone', async ({ page }) => {
    await page.addInitScript(DEMO_TOKEN_SCRIPT)
    await page.goto('/b/demo-bar/orders')

    const heading = page.getByRole('heading', { name: 'Your orders' })
    await expect(heading).toBeVisible()

    const titleLineCount = () =>
      heading.evaluate((element) => {
        const range = document.createRange()
        range.selectNodeContents(element)
        return range.getClientRects().length
      })
    expect(await titleLineCount()).toBe(1)

    const titleBlock = page.locator('.orders-header > div').first()
    const actions = page.locator('.feedback-header-group')
    const titleBox = await titleBlock.boundingBox()
    const actionsBox = await actions.boundingBox()
    expect(titleBox).not.toBeNull()
    expect(actionsBox).not.toBeNull()
    expect(actionsBox!.y).toBeGreaterThanOrEqual(titleBox!.y + titleBox!.height - 1)

    const backLink = page.getByRole('link', { name: 'Back to menu' })
    const feedbackButton = page.getByRole('button', { name: 'Send feedback' })
    await expect(backLink).toBeVisible()
    await expect(feedbackButton).toBeVisible()
    expect((await backLink.boundingBox())!.height).toBeGreaterThanOrEqual(44)
    expect((await feedbackButton.boundingBox())!.height).toBeGreaterThanOrEqual(44)
    await screenshot(page, 'guest-orders-mobile-header.png')

    await page.setViewportSize({ width: 320, height: 844 })
    expect(await titleLineCount()).toBe(1)
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBe(true)

    await page.setViewportSize({ width: 1280, height: 800 })
    const desktopTitleBox = await titleBlock.boundingBox()
    const desktopActionsBox = await actions.boundingBox()
    expect(desktopTitleBox).not.toBeNull()
    expect(desktopActionsBox).not.toBeNull()
    expect(desktopActionsBox!.x).toBeGreaterThan(
      desktopTitleBox!.x + desktopTitleBox!.width,
    )
    expect(Math.abs(desktopActionsBox!.y - desktopTitleBox!.y)).toBeLessThan(20)
  })
})

test.describe('My orders polling failures', () => {
  test.use({ viewport: { width: 390, height: 844 } })

  const HELPER_TEXT = 'Status updates automatically while this page is open'
  const RETRY_TEXT = "Couldn't refresh order status — retrying…"

  function pollOrder(status: string) {
    return {
      id: 'order-poll-failure',
      guest_name: 'Alex',
      status,
      payment_status: 'not_required',
      total_cents: 1200,
      note: '',
      created_at: '2026-12-21T00:10:00Z',
      updated_at: '2026-12-21T00:14:00Z',
      items: [
        {
          id: 'item-poll-failure',
          drink_id: 'drink-negroni',
          drink_name: 'Negroni',
          unit_price_cents: 1200,
          quantity: 1,
          note: '',
        },
      ],
      status_history: [],
    }
  }

  test('shows a retrying status on poll failure and recovers', async ({ page }) => {
    let mode: 'initial' | 'failing' | 'recovered' = 'initial'
    await page.route(/\/api\/bars\/demo-bar\/orders\?guest_token=/, async (route) => {
      if (mode === 'failing') {
        await route.fulfill({
          status: 503,
          contentType: 'application/json',
          body: JSON.stringify({ detail: 'Service unavailable' }),
        })
        return
      }
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          orders: [pollOrder(mode === 'recovered' ? 'ready' : 'preparing')],
        }),
      })
    })
    await page.addInitScript(DEMO_TOKEN_SCRIPT)
    await page.goto('/b/demo-bar/orders')

    await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
    await expect(page.locator('.order-status-badge')).toHaveText('Preparing')
    await expect(page.getByText(HELPER_TEXT)).toBeVisible()

    mode = 'failing'
    const retryStatus = page.locator('.orders-poll-error')
    await expect(retryStatus).toBeVisible({ timeout: 10_000 })
    await expect(retryStatus).toHaveText(RETRY_TEXT)
    await expect(retryStatus).toHaveAttribute('role', 'status')
    await expect(page.getByText(HELPER_TEXT)).toHaveCount(0)
    await screenshot(page, 'guest-orders-poll-retry.png')

    mode = 'recovered'
    await expect(retryStatus).toHaveCount(0, { timeout: 10_000 })
    await expect(page.getByText(HELPER_TEXT)).toBeVisible()
    await expect(page.locator('.order-status-badge')).toHaveText('Ready')
    await screenshot(page, 'guest-orders-poll-recovered.png')
  })

  test('shows Table unavailable when a table-mode poll returns 410', async ({ page }) => {
    let expired = false
    await page.route(/\/api\/bars\/_tables\/poll-table-token$/, async (route) => {
      await route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          bar: {
            slug: 'demo-bar',
            name: 'The Home Bar',
            tagline: '',
            currency: 'USD',
            payments_enabled: false,
          },
          table: { id: 'table-poll', label: '4' },
        }),
      })
    })
    await page.route(
      /\/api\/bars\/_tables\/poll-table-token\/orders\?guest_token=/,
      async (route) => {
        if (expired) {
          await route.fulfill({
            status: 410,
            contentType: 'application/json',
            body: JSON.stringify({ detail: 'Table is unavailable' }),
          })
          return
        }
        await route.fulfill({
          status: 200,
          contentType: 'application/json',
          body: JSON.stringify({ orders: [pollOrder('preparing')] }),
        })
      },
    )
    await page.addInitScript(DEMO_TOKEN_SCRIPT)
    await page.goto('/t/poll-table-token/orders')

    await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
    await expect(page.locator('.order-status-badge')).toHaveText('Preparing')

    expired = true
    await expect(
      page.getByRole('heading', { name: 'Table unavailable' }),
    ).toBeVisible({ timeout: 10_000 })
    await expect(page.locator('.orders-poll-error')).toHaveCount(0)
    await expect(page.locator('.order-card')).toHaveCount(0)
    await expect(page.getByLabel('Restaurant link or slug')).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Open menu' })).toHaveCount(0)
    await screenshot(page, 'guest-orders-poll-table-unavailable.png')
  })
})

test('guest reorder skips unavailable drinks and explains what was skipped', async ({
  page,
}) => {
  const orderPosts: string[] = []
  page.on('request', (request) => {
    if (
      request.method() === 'POST' &&
      new URL(request.url()).pathname === '/api/bars/demo-bar/orders'
    ) {
      orderPosts.push(request.url())
    }
  })
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar/orders')

  const mixedCard = page.locator('.order-card').filter({ hasText: 'Old Fashioned' })
  await expect(mixedCard).toBeVisible()
  const orderAgain = mixedCard.getByRole('link', {
    name: /^Order again: Order for Alex \(Old Fashioned × 2, House Lager × 1\) placed /,
  })
  await expect(orderAgain).toHaveAttribute('href', '/b/demo-bar?reorder=order-mixed')
  await orderAgain.click()

  await expect(page).toHaveURL(/\/b\/demo-bar$/)
  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()
  await expect(dialog.locator('.cart-line')).toHaveCount(1)
  await expect(dialog.locator('.cart-lines')).toContainText('Old Fashioned')
  await expect(dialog.locator('.cart-lines')).not.toContainText('House Lager')
  await expect(dialog.locator('.cart-qty')).toHaveText('2')
  await expect(dialog).toContainText('$26.00')
  await expect(dialog.getByRole('status')).toHaveText(
    'Unavailable items skipped: House Lager',
  )
  expect(orderPosts).toEqual([])
  await screenshot(page, 'guest-reorder-skipped.png')
})
