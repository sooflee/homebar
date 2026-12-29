import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Locator } from '@playwright/test'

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
  const negroniItem = cardA.locator('.queue-item').filter({ hasText: '1 × Negroni' })
  await expect(negroniItem.locator('.queue-item-note')).toHaveText('Note: extra orange')
  await expect(cardA.locator('.queue-note')).toHaveText('Note: No ice')
  await expect(cardA.locator('.queue-item .queue-note')).toHaveCount(0)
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

  page.once('dialog', (dialog) => {
    expect(dialog.message()).toBe(`Cancel order for ${guestBName}?`)
    void dialog.accept()
  })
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

test('staff confirms before cancelling an order and can keep it', async ({ page }) => {
  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const guestName = `Confirm Cancel Guest ${suffix}`

  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  const created = await page.request.post('/api/bars/demo-bar/orders', {
    data: {
      guest_token: `queue-confirm-cancel-${suffix}`,
      guest_name: guestName,
      items: [{ drink_id: 'drink-negroni', quantity: 1 }],
    },
  })
  expect(created.status()).toBe(201)
  const createdOrder = (await created.json()) as { id: string }

  const patchUrls: string[] = []
  page.on('request', (request) => {
    if (request.method() === 'PATCH' && request.url().includes('/api/staff/orders/')) {
      patchUrls.push(request.url())
    }
  })

  try {
    await page.goto('/staff/queue')
    await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

    const card = page.getByRole('listitem').filter({ hasText: guestName }).last()
    await expect(card).toBeVisible()
    await expect(card.locator('.queue-status')).toHaveText('pending')
    const cancelButton = card.getByRole('button', { name: `Cancel order for ${guestName}` })
    await expect(
      card.getByRole('button', { name: `Accept order for ${guestName}` }),
    ).toBeVisible()
    await expect(cancelButton).toBeVisible()
    await screenshot(page, 'staff-queue-cancel-guard.png')

    let dismissedMessage = ''
    page.once('dialog', (dialog) => {
      dismissedMessage = dialog.message()
      void dialog.dismiss()
    })
    await cancelButton.click()
    await expect.poll(() => dismissedMessage).toBe(`Cancel order for ${guestName}?`)
    await expect(card).toBeVisible()
    await expect(card.locator('.queue-status')).toHaveText('pending')
    expect(patchUrls).toHaveLength(0)
    await screenshot(page, 'staff-queue-cancel-dismissed.png')

    let acceptedMessage = ''
    page.once('dialog', (dialog) => {
      acceptedMessage = dialog.message()
      void dialog.accept()
    })
    await cancelButton.click()
    await expect.poll(() => acceptedMessage).toBe(`Cancel order for ${guestName}?`)
    await expect(page.getByRole('listitem').filter({ hasText: guestName })).toHaveCount(0)
    expect(patchUrls).toHaveLength(1)
    await screenshot(page, 'staff-queue-cancel-confirmed.png')
  } finally {
    try {
      await page.request.patch(`/api/staff/orders/${createdOrder.id}`, {
        data: { status: 'cancelled' },
      })
    } catch {
      // Best-effort cleanup of the test order.
    }
  }
})

test('queue cards label order and item notes so they cannot be misattributed', async ({
  page,
}) => {
  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const guestName = `Note Labels Guest ${suffix}`

  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  const created = await page.request.post('/api/bars/demo-bar/orders', {
    data: {
      guest_token: `queue-notes-${suffix}`,
      guest_name: guestName,
      note: 'No ice on the Negroni',
      items: [
        { drink_id: 'drink-negroni', quantity: 1, note: 'extra orange' },
        { drink_id: 'drink-margarita', quantity: 1 },
        { drink_id: 'drink-old-fashioned', quantity: 1 },
      ],
    },
  })
  expect(created.status()).toBe(201)
  const createdOrder = (await created.json()) as { id: string }

  try {
    await page.goto('/staff/queue')
    await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

    const card = page.getByRole('listitem').filter({ hasText: guestName }).last()
    await expect(card).toBeVisible()

    const negroniItem = card.locator('.queue-item').filter({ hasText: 'Negroni' })
    const margaritaItem = card.locator('.queue-item').filter({ hasText: 'Margarita' })
    const oldFashionedItem = card.locator('.queue-item').filter({ hasText: 'Old Fashioned' })

    await expect(negroniItem.locator('.queue-item-note')).toHaveText('Note: extra orange')
    await expect(margaritaItem.locator('.queue-item-note')).toHaveCount(0)
    await expect(oldFashionedItem.locator('.queue-item-note')).toHaveCount(0)
    await expect(card.locator('.queue-note')).toHaveText('Note: No ice on the Negroni')
    await expect(card.locator('.queue-item .queue-note')).toHaveCount(0)
    await expect(card.locator('.queue-item-note')).toHaveCount(1)

    await screenshot(page, 'staff-queue-note-labels.png')
  } finally {
    await page.request.patch(`/api/staff/orders/${createdOrder.id}`, {
      data: { status: 'cancelled' },
    })
  }
})

test('repeated order actions have distinct accessible names', async ({ page }) => {
  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const guestAName = `Accessible Guest A ${suffix}`
  const guestBName = `Accessible Guest B ${suffix}`

  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  for (const [index, guestName] of [guestAName, guestBName].entries()) {
    const order = await page.request.post('/api/bars/demo-bar/orders', {
      data: {
        guest_token: `queue-a11y-${index}-${suffix}`,
        guest_name: guestName,
        items: [{ drink_id: 'drink-negroni', quantity: 1 }],
      },
    })
    expect(order.status()).toBe(201)
  }

  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

  const acceptA = page.getByRole('button', { name: `Accept order for ${guestAName}` })
  const cancelA = page.getByRole('button', { name: `Cancel order for ${guestAName}` })
  const acceptB = page.getByRole('button', { name: `Accept order for ${guestBName}` })
  const cancelB = page.getByRole('button', { name: `Cancel order for ${guestBName}` })
  await expect(acceptA).toBeVisible()
  await expect(cancelA).toBeVisible()
  await expect(acceptB).toBeVisible()
  await expect(cancelB).toBeVisible()

  const cardA = page.getByRole('listitem').filter({ hasText: guestAName }).last()
  const cardB = page.getByRole('listitem').filter({ hasText: guestBName }).last()

  for (const card of [cardA, cardB]) {
    await expect(card.locator('time')).toHaveCount(1)
    await expect(card.locator('time')).toBeVisible()
    expect(await card.locator('time').getAttribute('aria-hidden')).toBeNull()
    expect((await card.locator('time').innerText()).trim()).not.toBe('')
  }

  // Scope uniqueness to this test's distinct guest names: other specs share the demo bar and
  // may leave same-name orders (e.g. "Alex") whose names match per the spec's naming formula.
  const actionLabels = async (action: 'Accept' | 'Cancel') => [
    await cardA
      .locator(`button[aria-label^="${action} order for "]`)
      .getAttribute('aria-label'),
    await cardB
      .locator(`button[aria-label^="${action} order for "]`)
      .getAttribute('aria-label'),
  ]
  const acceptLabels = await actionLabels('Accept')
  expect(acceptLabels).toEqual([
    `Accept order for ${guestAName}`,
    `Accept order for ${guestBName}`,
  ])
  expect(new Set(acceptLabels).size).toBe(2)

  const cancelLabels = await actionLabels('Cancel')
  expect(cancelLabels).toEqual([
    `Cancel order for ${guestAName}`,
    `Cancel order for ${guestBName}`,
  ])
  expect(new Set(cancelLabels).size).toBe(2)

  await screenshot(page, 'staff-queue-accessible-names.png')

  await acceptA.click()
  await expect(cardA.locator('.queue-status')).toHaveText('accepted')
  await expect(cardB.locator('.queue-status')).toHaveText('pending')

  let cancelMessageA = ''
  page.once('dialog', (dialog) => {
    cancelMessageA = dialog.message()
    void dialog.accept()
  })
  await page.getByRole('button', { name: `Cancel order for ${guestAName}` }).click()
  await expect.poll(() => cancelMessageA).toBe(`Cancel order for ${guestAName}?`)
  let cancelMessageB = ''
  page.once('dialog', (dialog) => {
    cancelMessageB = dialog.message()
    void dialog.accept()
  })
  await page.getByRole('button', { name: `Cancel order for ${guestBName}` }).click()
  await expect.poll(() => cancelMessageB).toBe(`Cancel order for ${guestBName}?`)
  await expect(page.getByRole('listitem').filter({ hasText: guestAName })).toHaveCount(0)
  await expect(page.getByRole('listitem').filter({ hasText: guestBName })).toHaveCount(0)
})

test('same-name queue cards have distinct headings and action names', async ({ page }) => {
  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const duplicateName = `Riley ${suffix}`

  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  const specs = [
    { guestName: duplicateName, note: `dup-riley-a-${suffix}`, baseName: duplicateName },
    { guestName: duplicateName, note: `dup-riley-b-${suffix}`, baseName: duplicateName },
    { guestName: '', note: `dup-guest-a-${suffix}`, baseName: 'Guest' },
    { guestName: '', note: `dup-guest-b-${suffix}`, baseName: 'Guest' },
  ]
  const orderIds: string[] = []

  const escapeRegExp = (value: string) => value.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')

  const assertDistinct = async (cards: Locator[], baseName: string) => {
    expect(cards).toHaveLength(2)
    const details: string[] = []
    for (const card of cards) {
      const heading = card.locator('h2')
      await expect(heading).toBeVisible()
      const visibleText = await heading.evaluate((element) => {
        const clone = element.cloneNode(true) as HTMLElement
        clone.querySelectorAll('.visually-hidden').forEach((node) => node.remove())
        return clone.textContent?.trim() ?? ''
      })
      expect(visibleText).toBe(baseName)
      await expect(card.locator('time')).toHaveCount(1)
      const time = card.locator('time')
      await expect(time).toBeVisible()
      await expect(time).toHaveAttribute('aria-hidden', 'true')
      const timeText = await time.innerText()
      expect(timeText.trim()).not.toBe('')
      await expect(heading).toHaveAccessibleName(
        new RegExp(`^${escapeRegExp(baseName)} placed ${escapeRegExp(timeText)}`),
      )
      const detail = await heading.locator('.visually-hidden').textContent()
      expect(detail).toContain(`placed ${timeText}`)
      details.push((detail ?? '').trim())
    }
    expect(new Set(details).size).toBe(2)

    for (const action of ['Accept', 'Cancel'] as const) {
      const labels: Array<string | null> = []
      for (const card of cards) {
        const button = card.locator(`button[aria-label^="${action} order for "]`)
        await expect(button).toHaveText(action)
        const label = await button.getAttribute('aria-label')
        expect(label).toContain(`${action} order for ${baseName} placed `)
        labels.push(label)
      }
      expect(new Set(labels).size).toBe(2)
    }
  }

  try {
    for (const [index, spec] of specs.entries()) {
      const created = await page.request.post('/api/bars/demo-bar/orders', {
        data: {
          guest_token: `queue-dup-${index}-${suffix}`,
          guest_name: spec.guestName,
          note: spec.note,
          items: [{ drink_id: 'drink-negroni', quantity: 1 }],
        },
      })
      expect(created.status()).toBe(201)
      orderIds.push(((await created.json()) as { id: string }).id)
    }

    await page.goto('/staff/queue')
    await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

    const cardFor = (note: string) =>
      page.getByRole('listitem').filter({ hasText: note }).last()

    await expect(cardFor(specs[0].note)).toBeVisible()
    await assertDistinct(
      [cardFor(specs[0].note), cardFor(specs[1].note)],
      duplicateName,
    )
    await assertDistinct([cardFor(specs[2].note), cardFor(specs[3].note)], 'Guest')

    await screenshot(page, 'staff-queue-duplicate-names.png')
  } finally {
    for (const id of orderIds) {
      await page.request.patch(`/api/staff/orders/${id}`, {
        data: { status: 'cancelled' },
      })
    }
  }
})

test('signed-out visitor sees a sign-in prompt on the queue page', async ({ page }) => {
  const staffRequests: string[] = []
  page.on('request', (request) => {
    const url = new URL(request.url())
    if (url.pathname.startsWith('/api/staff/')) {
      staffRequests.push(`${request.method()} ${url.pathname}`)
    }
  })

  await page.goto('/staff/queue')

  await expect(
    page.getByRole('heading', { level: 1, name: 'Staff sign in required' }),
  ).toBeVisible()
  await expect(page.getByRole('alert')).toHaveText('Sign in as staff or admin to continue.')
  const link = page.getByRole('link', { name: 'Staff sign in' })
  await expect(link).toBeVisible()
  await expect(link).toHaveAttribute('href', '/staff')
  const hostLink = page.getByRole('link', { name: 'Host log in' })
  await expect(hostLink).toBeVisible()
  await expect(hostLink).toHaveAttribute('href', '/login')
  expect(staffRequests.length).toBeGreaterThan(0)
  expect(staffRequests.every((request) => request === 'GET /api/staff/me')).toBe(true)
  expect(staffRequests.some((request) => request.includes('/api/staff/orders'))).toBe(false)

  const results = await new AxeBuilder({ page }).analyze()
  const headingViolations = results.violations.filter(
    (violation) => violation.id === 'page-has-heading-one',
  )
  expect(headingViolations).toEqual([])

  await screenshot(page, 'staff-queue-signed-out.png')
})

test('queue header links to the menu manager', async ({ page }) => {
  await page.goto('/staff')
  await page.getByLabel('Shift code').fill('DEMO-2345-6789')
  await page.getByRole('button', { name: 'Start shift' }).click()
  await page.waitForURL('**/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

  const menuLink = page.locator('.queue-header').getByRole('link', { name: 'Menu' })
  await expect(menuLink).toBeVisible()
  await expect(menuLink).toHaveAttribute('href', '/staff/menu')
  const box = await menuLink.boundingBox()
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(44)

  await menuLink.click()
  await page.waitForURL('**/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
})

test('staff queue stops polling when the shift code is revoked mid-session', async ({
  page,
  playwright,
}, testInfo) => {
  const baseURL = (testInfo.project.use.baseURL as string | undefined) ?? 'http://127.0.0.1:4173'
  const suffix = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
  const adminContext = await playwright.request.newContext({ baseURL })

  try {
    const signup = await adminContext.post('/api/auth/signup', {
      data: {
        email: `revoked-staff-${suffix}@example.com`,
        password: 'password123',
        bar_name: `Revoked Bar ${suffix}`,
        slug: `revoked-bar-${suffix}`,
      },
    })
    expect(signup.status()).toBe(201)

    const created = await adminContext.post('/api/admin/shift-codes', {
      data: { label: 'Revoke mid-session', role: 'bartender' },
    })
    expect(created.status()).toBe(201)
    const createdBody = (await created.json()) as {
      code: string
      shift_code: { id: string }
    }

    const orderRequests: string[] = []
    page.on('request', (request) => {
      const url = new URL(request.url())
      if (request.method() === 'GET' && url.pathname === '/api/staff/orders') {
        orderRequests.push(url.pathname)
      }
    })

    await page.goto('/staff')
    await page.getByLabel('Shift code').fill(createdBody.code)
    await page.getByRole('button', { name: 'Start shift' }).click()
    await page.waitForURL('**/staff/queue')
    await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

    const revoke = await adminContext.delete(
      `/api/admin/shift-codes/${createdBody.shift_code.id}`,
    )
    expect(revoke.status()).toBe(204)

    await expect(
      page.getByRole('heading', { level: 1, name: 'Staff sign in required' }),
    ).toBeVisible({ timeout: 10000 })
    const countAtSignOut = orderRequests.length
    await page.waitForTimeout(6500)
    expect(orderRequests.length).toBe(countAtSignOut)
    await expect(page.getByRole('alert')).toHaveText(
      'Sign in as staff or admin to continue.',
    )
    await expect(page.getByRole('link', { name: 'Host log in' })).toHaveAttribute(
      'href',
      '/login',
    )
    await screenshot(page, 'staff-queue-session-revoked.png')
  } finally {
    await adminContext.dispose()
  }
})

test('staff recovers from a queue load error with Retry', async ({ page }) => {
  const suffix = `${Date.now()}-${Math.random().toString(36).slice(2, 8)}`
  const guestName = `Retry Guest ${suffix}`

  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  let allowLoad = false
  await page.route('**/api/staff/me', async (route) => {
    if (!allowLoad) {
      await route.fulfill({
        status: 500,
        contentType: 'application/json',
        body: JSON.stringify({ detail: 'Server error' }),
      })
      return
    }
    await route.continue()
  })

  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { level: 1, name: 'Order queue' })).toBeVisible()
  await expect(page.getByRole('alert')).toHaveText('Could not load queue')
  const retry = page.getByRole('button', { name: 'Retry' })
  await expect(retry).toBeVisible()
  await screenshot(page, 'staff-queue-load-error.png')

  const created = await page.request.post('/api/bars/demo-bar/orders', {
    data: {
      guest_token: `queue-retry-${suffix}`,
      guest_name: guestName,
      items: [{ drink_id: 'drink-negroni', quantity: 1 }],
    },
  })
  expect(created.status()).toBe(201)
  const createdOrder = (await created.json()) as { id: string }

  allowLoad = true
  await retry.click()
  try {
    await expect(page.getByRole('alert')).toHaveCount(0)
    await expect(page.getByRole('listitem').filter({ hasText: guestName }).last()).toBeVisible()
    await screenshot(page, 'staff-queue-retry-recovered.png')
  } finally {
    await page.request.patch(`/api/staff/orders/${createdOrder.id}`, {
      data: { status: 'cancelled' },
    })
  }
})

test('staff signs out from the queue and returns to the sign-in page', async ({ page }) => {
  await page.goto('/staff')
  await page.getByLabel('Shift code').fill('DEMO-2345-6789')
  await page.getByRole('button', { name: 'Start shift' }).click()
  await page.waitForURL('**/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

  const signOut = page.getByRole('button', { name: 'Sign out' })
  await expect(signOut).toBeVisible()
  const box = await signOut.boundingBox()
  expect(box?.height ?? 0).toBeGreaterThanOrEqual(44)
  await expect(page.locator('.queue-header').getByRole('button', { name: 'Sign out' })).toBeVisible()

  await page.setViewportSize({ width: 768, height: 1024 })
  await screenshot(page, 'staff-queue-sign-out.png')

  await signOut.click()
  await page.waitForURL('**/staff')
  await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()
  await expect(page.getByLabel('Shift code')).toBeVisible()

  const me = await page.request.get('/api/staff/me')
  expect(me.status()).toBe(401)
})

test('staff gets a new-order alert and can print a ticket from the queue', async ({
  page,
  playwright,
}, testInfo) => {
  const baseURL =
    (testInfo.project.use.baseURL as string | undefined) ?? 'http://127.0.0.1:4173'
  const suffix = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
  const email = `queue-alert-${suffix}@example.com`
  const slug = `queue-alert-${suffix}`
  const barName = `Queue Alert Bar ${suffix}`
  const existingName = `Alert Existing ${suffix}`
  const newName = `Alert New ${suffix}`

  const adminContext = await playwright.request.newContext({ baseURL })
  let existingOrderId: string | null = null
  let newOrderId: string | null = null
  try {
    const signup = await adminContext.post('/api/auth/signup', {
      data: { email, password: 'password123', bar_name: barName, slug },
    })
    expect(signup.status()).toBe(201)

    const category = await adminContext.post('/api/staff/menu/categories', {
      data: { name: 'Cocktails', sort_order: 0 },
    })
    expect(category.status()).toBe(201)
    const categoryId = ((await category.json()) as { category: { id: string } }).category.id
    const drink = await adminContext.post('/api/staff/menu/drinks', {
      data: { name: 'Negroni', category_id: categoryId, price_cents: 1200 },
    })
    expect(drink.status()).toBe(201)
    const drinkId = ((await drink.json()) as { drink: { id: string } }).drink.id

    const shiftCode = await adminContext.post('/api/admin/shift-codes', {
      data: { label: 'Alert staff', role: 'server' },
    })
    expect(shiftCode.status()).toBe(201)
    const code = ((await shiftCode.json()) as { code: string }).code

    const existingOrder = await page.request.post(`/api/bars/${slug}/orders`, {
      data: {
        guest_token: `queue-alert-existing-${suffix}`,
        guest_name: existingName,
        items: [{ drink_id: drinkId, quantity: 1 }],
      },
    })
    expect(existingOrder.status()).toBe(201)
    existingOrderId = ((await existingOrder.json()) as { id: string }).id

    const login = await page.request.post('/api/staff/session', { data: { code } })
    expect(login.status()).toBe(200)

    await page.addInitScript(() => {
      const state = window as unknown as { __printCalls?: number }
      state.__printCalls = 0
      window.print = () => {
        state.__printCalls = (state.__printCalls ?? 0) + 1
      }
    })

    await page.goto('/staff/queue')
    await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
    await expect(
      page.getByRole('listitem').filter({ hasText: existingName }).last(),
    ).toBeVisible()
    await expect(page.getByRole('status')).toHaveText('')
    await expect(page).toHaveTitle('Order queue — Opentap')

    const created = await page.request.post(`/api/bars/${slug}/orders`, {
      data: {
        guest_token: `queue-alert-new-${suffix}`,
        guest_name: newName,
        note: 'Print me',
        items: [{ drink_id: drinkId, quantity: 2, note: 'extra orange' }],
      },
    })
    expect(created.status()).toBe(201)
    newOrderId = ((await created.json()) as { id: string }).id

    const newCard = page.getByRole('listitem').filter({ hasText: newName }).last()
    await expect(newCard).toBeVisible({ timeout: 10000 })
    await expect(page.getByRole('status')).toContainText(newName)
    await expect(page.getByRole('status')).toContainText(/new order/i)
    await expect(page).toHaveTitle(/new order.*Order queue/)
    const printButton = newCard.getByRole('button', {
      name: `Print ticket for ${newName}`,
    })
    await expect(printButton).toBeVisible()
    await expect(printButton).toHaveText('Print ticket')
    await screenshot(page, 'staff-new-order-ticket.png')

    await printButton.click()
    await expect
      .poll(() =>
        page.evaluate(
          () => (window as unknown as { __printCalls?: number }).__printCalls ?? 0,
        ),
      )
      .toBe(1)

    await page.emulateMedia({ media: 'print' })
    const ticket = page.locator('.order-ticket')
    await expect(ticket).toBeVisible()
    await expect(ticket).toContainText(barName)
    await expect(ticket).toContainText(newName)
    await expect(ticket).toContainText(`#${newOrderId.slice(0, 6)}`)
    await expect(ticket).toContainText('2 × Negroni')
    await expect(ticket).toContainText('extra orange')
    await expect(ticket).toContainText('Note: Print me')
    await expect(ticket).toContainText('pending')
    await expect(page.locator('.queue-header')).toBeHidden()
    await expect(page.locator('.queue-header')).toHaveCSS('display', 'none')
    await expect(page.locator('.queue-list')).toHaveCSS('display', 'none')
    await expect(page.locator('.queue-actions').first()).toBeHidden()
    await page.emulateMedia({ media: 'screen' })

    await page.getByRole('button', { name: 'Dismiss new order alert' }).click()
    await expect(page.getByRole('status')).toHaveText('')
    await expect(page).toHaveTitle('Order queue — Opentap')
  } finally {
    for (const id of [existingOrderId, newOrderId]) {
      if (!id) continue
      await page.request.patch(`/api/staff/orders/${id}`, {
        data: { status: 'cancelled' },
      })
    }
    await adminContext.dispose()
  }
})
