import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import GuestOrdersPage from '../pages/GuestOrdersPage'

const menuPayload = {
  bar: {
    slug: 'demo-bar',
    name: 'The Home Bar',
    tagline: 'Cocktails, cold beer, good company',
    currency: 'USD',
    payments_enabled: false,
  },
  categories: [],
  drinks: [],
}

function makeOrder(id: string, status = 'preparing', guestName = 'Alex') {
  return {
    id,
    guest_name: guestName,
    status,
    payment_status: 'not_required',
    total_cents: 1200,
    note: '',
    created_at: '2026-12-21T00:10:00Z',
    updated_at: '2026-12-21T00:14:00Z',
    items: [
      {
        id: `item-${id}`,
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

function installFetch(
  shouldFail: () => boolean,
  getOrders: () => unknown[] = () => [makeOrder('order-1')],
) {
  const calls = { bar: 0, orders: 0 }
  const mockFetch = vi.fn((url: string) => {
    if (url === '/api/bars/demo-bar') {
      calls.bar += 1
      if (shouldFail()) return Promise.reject(new Error('network down'))
      return Promise.resolve({ ok: true, status: 200, json: async () => menuPayload })
    }
    if (url.startsWith('/api/bars/demo-bar/orders?guest_token=')) {
      calls.orders += 1
      if (shouldFail()) return Promise.reject(new Error('network down'))
      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => ({ orders: getOrders() }),
      })
    }
    if (url === '/api/bars/funnel-events') {
      return Promise.resolve({ ok: true, status: 202, json: async () => ({}) })
    }
    return Promise.reject(new Error(`unexpected fetch ${url}`))
  })
  vi.stubGlobal('fetch', mockFetch)
  return { mockFetch, calls }
}

function renderOrders() {
  localStorage.setItem('homebar_guest_token', 'secret-token')
  return render(
    <MemoryRouter initialEntries={['/b/demo-bar/orders']}>
      <Routes>
        <Route path="/b/:slug/orders" element={<GuestOrdersPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

afterEach(() => {
  vi.useRealTimers()
  localStorage.clear()
})

describe('GuestOrdersPage load retry', () => {
  it('retries the orders load after a network error', async () => {
    let fail = true
    const { calls } = installFetch(() => fail)
    renderOrders()

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Could not load orders' }),
    ).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Back to Opentap' })).toBeTruthy()

    fail = false
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Your orders' }),
    ).toBeTruthy()
    expect(screen.getByText('Alex')).toBeTruthy()
    expect(calls.bar).toBe(2)
    expect(calls.orders).toBe(2)
  })

  it('keeps the Retry button when the orders retry fails again', async () => {
    const { calls } = installFetch(() => true)
    renderOrders()

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Could not load orders' }),
    ).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    await waitFor(() => {
      expect(calls.bar).toBe(2)
      expect(calls.orders).toBe(2)
    })

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Could not load orders' }),
    ).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeTruthy()
  })
})

describe('GuestOrdersPage auto-update helper', () => {
  const HELPER_TEXT = 'Status updates automatically while this page is open'

  it('shows the auto-update helper while an active order is displayed', async () => {
    installFetch(
      () => false,
      () => [makeOrder('order-1', 'preparing')],
    )
    renderOrders()

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Your orders' }),
    ).toBeTruthy()
    const helper = screen.getByText(HELPER_TEXT)
    expect(helper).toBeTruthy()
    expect(helper.closest('.orders-live-region')).toBeNull()
    expect(helper.getAttribute('role')).toBeNull()
    expect(helper.getAttribute('aria-live')).toBeNull()
  })

  it('omits the auto-update helper when all orders are terminal', async () => {
    installFetch(
      () => false,
      () => [makeOrder('order-1', 'served'), makeOrder('order-2', 'cancelled')],
    )
    renderOrders()

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Your orders' }),
    ).toBeTruthy()
    expect(screen.getByText('Served')).toBeTruthy()
    expect(screen.queryByText(HELPER_TEXT)).toBeNull()
  })

  it('omits the auto-update helper when there are no orders', async () => {
    installFetch(
      () => false,
      () => [],
    )
    renderOrders()

    expect(await screen.findByText('No orders yet')).toBeTruthy()
    expect(screen.queryByText(HELPER_TEXT)).toBeNull()
  })
})

describe('GuestOrdersPage not-found state', () => {
  it('shows a complete recovery sentence when the bar is not found', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: false,
      status: 404,
      json: async () => ({ detail: 'Bar not found' }),
    })
    vi.stubGlobal('fetch', mockFetch)
    localStorage.setItem('homebar_guest_token', 'secret-token')

    render(
      <MemoryRouter initialEntries={['/b/does-not-exist/orders']}>
        <Routes>
          <Route path="/b/:slug/orders" element={<GuestOrdersPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'Restaurant not found' })
    const link = screen.getByRole('link', { name: 'Back to Opentap' })
    expect(link.getAttribute('href')).toBe('/')
    expect(link.closest('p')?.textContent).toBe(
      "We couldn't find a restaurant at this link. Check the link for typos, or use Back to Opentap.",
    )
  })

  it('offers an inline retry form on restaurant not found', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: false,
      status: 404,
      json: async () => ({ detail: 'Bar not found' }),
    })
    vi.stubGlobal('fetch', mockFetch)
    localStorage.setItem('homebar_guest_token', 'secret-token')

    render(
      <MemoryRouter initialEntries={['/b/does-not-exist/orders']}>
        <Routes>
          <Route path="/b/:slug/orders" element={<GuestOrdersPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'Restaurant not found' })
    const input = screen.getByLabelText('Restaurant link or slug') as HTMLInputElement
    expect(input.value).toBe('/b/does-not-exist')
    expect(screen.getByRole('button', { name: 'Open menu' })).toBeTruthy()
  })

  it('keeps Table unavailable without a retry form', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: false,
      status: 410,
      json: async () => ({ detail: 'Table is unavailable' }),
    })
    vi.stubGlobal('fetch', mockFetch)
    localStorage.setItem('homebar_guest_token', 'secret-token')

    render(
      <MemoryRouter initialEntries={['/t/demo-table-token/orders']}>
        <Routes>
          <Route path="/t/:qrToken/orders" element={<GuestOrdersPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'Table unavailable' })
    expect(screen.queryByLabelText('Restaurant link or slug')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Open menu' })).toBeNull()
  })
})

describe('GuestOrdersPage money snapshots', () => {
  function installSnapshotFetch(orders: unknown[]) {
    const mockFetch = vi.fn((url: string) => {
      if (url === '/api/bars/demo-bar') {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            bar: {
              slug: 'demo-bar',
              name: 'Yen Bar',
              tagline: '',
              currency: 'JPY',
              price_exponent_mode: 'minor_units',
              payments_enabled: false,
            },
          }),
        })
      }
      if (url.startsWith('/api/bars/demo-bar/orders?guest_token=')) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({ orders }),
        })
      }
      if (url === '/api/bars/funnel-events') {
        return Promise.resolve({ ok: true, status: 202, json: async () => ({}) })
      }
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    })
    vi.stubGlobal('fetch', mockFetch)
  }

  it('renders historical snapshots after the bar mode changes', async () => {
    const historical = {
      ...makeOrder('order-historical', 'served'),
      currency: 'USD',
      price_exponent_mode: 'legacy_100',
    }
    const current = {
      ...makeOrder('order-current', 'served'),
      currency: 'JPY',
      price_exponent_mode: 'minor_units',
      total_cents: 500,
      items: [
        {
          id: 'item-current',
          drink_id: 'drink-sake',
          drink_name: 'Sake',
          unit_price_cents: 500,
          quantity: 1,
          note: '',
        },
      ],
    }
    installSnapshotFetch([historical, current])
    renderOrders()

    await screen.findByRole('heading', { name: 'Your orders' })
    const cards = screen.getAllByRole('listitem').filter((item) =>
      item.classList.contains('order-card'),
    )
    expect(cards[0].textContent).toContain('$12.00')
    expect(cards[1].textContent).toContain('¥500')
  })

  it('treats a NULL order mode as legacy_100 instead of falling back to the bar mode', async () => {
    const order = {
      ...makeOrder('order-null-mode', 'served'),
      currency: 'JPY',
      price_exponent_mode: null,
      total_cents: 500,
      items: [
        {
          id: 'item-null-mode',
          drink_id: 'drink-sake',
          drink_name: 'Sake',
          unit_price_cents: 500,
          quantity: 1,
          note: '',
        },
      ],
    }
    installSnapshotFetch([order])
    renderOrders()

    await screen.findByRole('heading', { name: 'Your orders' })
    const card = screen
      .getAllByRole('listitem')
      .find((item) => item.classList.contains('order-card'))
    expect(card?.textContent).toContain('¥5')
    expect(card?.textContent).not.toContain('¥500')
  })
})

describe('GuestOrdersPage Pay now checkout', () => {
  type FetchCall = {
    url: string
    method: string
    body?: string
    headers?: Record<string, string>
  }

  function makeUnpaidOrder(overrides: Record<string, unknown> = {}) {
    return {
      ...makeOrder('order-unpaid', 'preparing', 'Alex'),
      payment_status: 'unpaid',
      payment_state: null,
      ...overrides,
    }
  }

  function jsonResponse(
    body: unknown,
    status = 200,
    headers: Record<string, string> = {},
  ) {
    return Promise.resolve({
      ok: status >= 200 && status < 300,
      status,
      headers: {
        get: (name: string) =>
          headers[name] ?? headers[name.toLowerCase()] ?? null,
      },
      json: async () => body,
    })
  }

  function installCheckoutFetch({
    menuUrl,
    ordersUrl,
    getOrders,
    checkoutUrl,
    checkoutResponse,
  }: {
    menuUrl: string
    ordersUrl: string
    getOrders: () => unknown[]
    checkoutUrl: string
    checkoutResponse: () => Promise<{
      ok: boolean
      status: number
      headers?: { get: (name: string) => string | null }
      json: () => Promise<unknown>
    }>
  }) {
    const calls: FetchCall[] = []
    const mockFetch = vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method ?? 'GET'
      calls.push({
        url,
        method,
        body: typeof init?.body === 'string' ? init.body : undefined,
        headers: init?.headers as Record<string, string> | undefined,
      })
      if (method === 'POST' && url === checkoutUrl) {
        return checkoutResponse()
      }
      if (url === menuUrl) {
        return jsonResponse({
          ...menuPayload,
          bar: { ...menuPayload.bar, payments_enabled: true },
        })
      }
      if (url === ordersUrl) {
        return jsonResponse({ orders: getOrders() })
      }
      if (url === '/api/bars/funnel-events') {
        return jsonResponse({}, 202)
      }
      return Promise.reject(new Error(`unexpected fetch ${method} ${url}`))
    })
    vi.stubGlobal('fetch', mockFetch)
    return { mockFetch, calls }
  }

  function renderGuestOrders({
    entry,
    routePath,
    redirect = vi.fn(),
  }: {
    entry: string
    routePath: string
    redirect?: (url: string) => void
  }) {
    localStorage.setItem('homebar_guest_token', 'secret-token')
    return render(
      <MemoryRouter initialEntries={[entry]}>
        <Routes>
          <Route
            path={routePath}
            element={<GuestOrdersPage redirect={redirect} />}
          />
        </Routes>
      </MemoryRouter>,
    )
  }

  it('posts to the legacy checkout endpoint and redirects to the checkout URL', async () => {
    const redirect = vi.fn()
    const { calls } = installCheckoutFetch({
      menuUrl: '/api/bars/demo-bar',
      ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
      getOrders: () => [makeUnpaidOrder()],
      checkoutUrl: '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
      checkoutResponse: () =>
        jsonResponse({
          checkout_url: 'https://checkout.example/session-1',
          expires_at: '2099-01-01T00:00:00Z',
        }),
    })
    renderGuestOrders({
      entry: '/b/demo-bar/orders',
      routePath: '/b/:slug/orders',
      redirect,
    })

    fireEvent.click(await screen.findByRole('button', { name: /^Pay now: / }))

    await waitFor(() => {
      expect(redirect).toHaveBeenCalledWith('https://checkout.example/session-1')
    })
    const post = calls.find(
      (call) =>
        call.method === 'POST' &&
        call.url === '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
    )
    expect(post).toMatchObject({
      url: '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
      method: 'POST',
      body: JSON.stringify({ guest_token: 'secret-token' }),
      headers: { 'Content-Type': 'application/json' },
    })
  })

  it('posts to the table checkout endpoint and redirects to the checkout URL', async () => {
    const redirect = vi.fn()
    const { calls } = installCheckoutFetch({
      menuUrl: '/api/bars/_tables/table-token',
      ordersUrl: '/api/bars/_tables/table-token/orders?guest_token=secret-token',
      getOrders: () => [makeUnpaidOrder()],
      checkoutUrl:
        '/api/bars/_tables/table-token/orders/order-unpaid/checkout-session',
      checkoutResponse: () =>
        jsonResponse({ checkout_url: 'https://checkout.example/session-2' }),
    })
    renderGuestOrders({
      entry: '/t/table-token/orders',
      routePath: '/t/:qrToken/orders',
      redirect,
    })

    fireEvent.click(await screen.findByRole('button', { name: /^Pay now: / }))

    await waitFor(() => {
      expect(redirect).toHaveBeenCalledWith('https://checkout.example/session-2')
    })
    const post = calls.find(
      (call) =>
        call.method === 'POST' &&
        call.url === '/api/bars/_tables/table-token/orders/order-unpaid/checkout-session',
    )
    expect(post).toMatchObject({
      url: '/api/bars/_tables/table-token/orders/order-unpaid/checkout-session',
      method: 'POST',
      body: JSON.stringify({ guest_token: 'secret-token' }),
    })
  })

  it('shows an inline status for 202, refreshes orders, and does not redirect', async () => {
    const redirect = vi.fn()
    const { calls } = installCheckoutFetch({
      menuUrl: '/api/bars/demo-bar',
      ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
      getOrders: () => [makeUnpaidOrder()],
      checkoutUrl: '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
      checkoutResponse: () =>
        jsonResponse({ detail: 'Checkout session is being created' }, 202),
    })
    renderGuestOrders({
      entry: '/b/demo-bar/orders',
      routePath: '/b/:slug/orders',
      redirect,
    })

    fireEvent.click(await screen.findByRole('button', { name: /^Pay now: / }))

    const status = await screen.findByText('Checkout session is being created')
    expect(status.getAttribute('role')).toBe('status')
    expect(redirect).not.toHaveBeenCalled()
    await waitFor(() => {
      expect(
        calls.filter(
          (call) =>
            call.url === '/api/bars/demo-bar/orders?guest_token=secret-token',
        ),
      ).toHaveLength(2)
    })
  })

  it('keeps the 202 status visible while the refreshed payment_state is creating', async () => {
    const redirect = vi.fn()
    let orders: unknown[] = [makeUnpaidOrder()]
    const { calls } = installCheckoutFetch({
      menuUrl: '/api/bars/demo-bar',
      ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
      getOrders: () => orders,
      checkoutUrl: '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
      checkoutResponse: () => {
        orders = [makeUnpaidOrder({ payment_state: 'creating' })]
        return jsonResponse({ detail: 'Checkout session is being created' }, 202)
      },
    })
    renderGuestOrders({
      entry: '/b/demo-bar/orders',
      routePath: '/b/:slug/orders',
      redirect,
    })

    fireEvent.click(await screen.findByRole('button', { name: /^Pay now: / }))

    expect(await screen.findByText('Checkout session is being created')).toBeTruthy()
    await waitFor(() => {
      expect(
        calls.filter(
          (call) =>
            call.url === '/api/bars/demo-bar/orders?guest_token=secret-token',
        ),
      ).toHaveLength(2)
    })
    expect(screen.getByText('Payment state: Creating')).toBeTruthy()
    expect(screen.getByText('Checkout session is being created')).toBeTruthy()
    expect(redirect).not.toHaveBeenCalled()
  })

  it('clears the 202 status once the refreshed order payment state updates', async () => {
    const redirect = vi.fn()
    let orders: unknown[] = [makeUnpaidOrder()]
    installCheckoutFetch({
      menuUrl: '/api/bars/demo-bar',
      ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
      getOrders: () => orders,
      checkoutUrl: '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
      checkoutResponse: () => {
        orders = [makeUnpaidOrder({ payment_state: 'open' })]
        return jsonResponse({ detail: 'Checkout session is being created' }, 202)
      },
    })
    renderGuestOrders({
      entry: '/b/demo-bar/orders',
      routePath: '/b/:slug/orders',
      redirect,
    })

    fireEvent.click(await screen.findByRole('button', { name: /^Pay now: / }))

    expect(await screen.findByText('Payment state: Open')).toBeTruthy()
    await waitFor(() => {
      expect(screen.queryByText('Checkout session is being created')).toBeNull()
    })
    expect(redirect).not.toHaveBeenCalled()
  })

  it('resumes an open checkout session from refreshed order data', async () => {
    const redirect = vi.fn()
    let orders: unknown[] = [makeUnpaidOrder()]
    installCheckoutFetch({
      menuUrl: '/api/bars/demo-bar',
      ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
      getOrders: () => orders,
      checkoutUrl: '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
      checkoutResponse: () => {
        orders = [
          makeUnpaidOrder({
            payment_state: 'open',
            checkout_url: 'https://checkout.example/resumed',
            expires_at: '2099-01-01T00:00:00Z',
          }),
        ]
        return jsonResponse(
          { detail: 'Checkout session is being created' },
          202,
          { 'Retry-After': '60' },
        )
      },
    })
    renderGuestOrders({
      entry: '/b/demo-bar/orders',
      routePath: '/b/:slug/orders',
      redirect,
    })

    fireEvent.click(await screen.findByRole('button', { name: /^Pay now: / }))

    await waitFor(() => {
      expect(redirect).toHaveBeenCalledWith('https://checkout.example/resumed')
    })
    expect(screen.queryByText('Payment state: Open')).toBeTruthy()
  })

  it('does not resume an expired open checkout session from polling', async () => {
    const redirect = vi.fn()
    let orders: unknown[] = [makeUnpaidOrder()]
    installCheckoutFetch({
      menuUrl: '/api/bars/demo-bar',
      ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
      getOrders: () => orders,
      checkoutUrl: '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
      checkoutResponse: () => {
        orders = [
          makeUnpaidOrder({
            payment_state: 'open',
            checkout_url: 'https://checkout.example/expired',
            expires_at: '2000-01-01T00:00:00Z',
          }),
        ]
        return jsonResponse(
          { detail: 'Checkout session is being created' },
          202,
          { 'Retry-After': '60' },
        )
      },
    })
    renderGuestOrders({
      entry: '/b/demo-bar/orders',
      routePath: '/b/:slug/orders',
      redirect,
    })

    fireEvent.click(await screen.findByRole('button', { name: /^Pay now: / }))

    expect(await screen.findByText('Payment state: Open')).toBeTruthy()
    expect(redirect).not.toHaveBeenCalled()
  })

  it(
    'keeps a checkout error visible when polling changes the order payment state',
    async () => {
      const redirect = vi.fn()
      let orders: unknown[] = [makeUnpaidOrder()]
      let finishCheckout:
        | ((response: {
            ok: boolean
            status: number
            json: () => Promise<unknown>
          }) => void)
        | undefined
      installCheckoutFetch({
        menuUrl: '/api/bars/demo-bar',
        ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
        getOrders: () => orders,
        checkoutUrl: '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
        checkoutResponse: () =>
          new Promise((resolve) => {
            finishCheckout = resolve
          }),
      })
      renderGuestOrders({
        entry: '/b/demo-bar/orders',
        routePath: '/b/:slug/orders',
        redirect,
      })

      fireEvent.click(await screen.findByRole('button', { name: /^Pay now: / }))
      orders = [makeUnpaidOrder({ payment_state: 'creating' })]

      expect(
        await screen.findByText('Payment state: Creating', {}, { timeout: 4500 }),
      ).toBeTruthy()
      finishCheckout?.({
        ok: false,
        status: 503,
        json: async () => ({ detail: 'Payment provider error' }),
      })

      const alert = await screen.findByRole('alert')
      expect(alert.textContent).toBe('Payment provider error')
      expect(redirect).not.toHaveBeenCalled()
    },
    8000,
  )

  it('shows an inline error when the checkout request fails at the network level', async () => {
    const redirect = vi.fn()
    installCheckoutFetch({
      menuUrl: '/api/bars/demo-bar',
      ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
      getOrders: () => [makeUnpaidOrder()],
      checkoutUrl: '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
      checkoutResponse: () => Promise.reject(new Error('network down')),
    })
    renderGuestOrders({
      entry: '/b/demo-bar/orders',
      routePath: '/b/:slug/orders',
      redirect,
    })

    fireEvent.click(await screen.findByRole('button', { name: /^Pay now: / }))

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe('Could not start payment. Please try again.')
    expect(redirect).not.toHaveBeenCalled()
  })

  it.each([
    ['missing checkout_url', {}],
    ['non-string checkout_url', { checkout_url: 42 }],
  ])('rejects a 200 response with %s', async (_label, body) => {
    const redirect = vi.fn()
    installCheckoutFetch({
      menuUrl: '/api/bars/demo-bar',
      ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
      getOrders: () => [makeUnpaidOrder()],
      checkoutUrl: '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
      checkoutResponse: () => jsonResponse(body),
    })
    renderGuestOrders({
      entry: '/b/demo-bar/orders',
      routePath: '/b/:slug/orders',
      redirect,
    })

    fireEvent.click(await screen.findByRole('button', { name: /^Pay now: / }))

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe('Invalid checkout link')
    expect(redirect).not.toHaveBeenCalled()
  })

  it('rejects a 200 response with a non-JSON body', async () => {
    const redirect = vi.fn()
    installCheckoutFetch({
      menuUrl: '/api/bars/demo-bar',
      ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
      getOrders: () => [makeUnpaidOrder()],
      checkoutUrl: '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
      checkoutResponse: () =>
        Promise.resolve({
          ok: true,
          status: 200,
          json: async () => {
            throw new SyntaxError('Unexpected token')
          },
        }),
    })
    renderGuestOrders({
      entry: '/b/demo-bar/orders',
      routePath: '/b/:slug/orders',
      redirect,
    })

    fireEvent.click(await screen.findByRole('button', { name: /^Pay now: / }))

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe('Invalid checkout link')
    expect(redirect).not.toHaveBeenCalled()
  })

  it.each([409, 422, 429, 503])(
    'shows an accessible inline error for %i without redirecting',
    async (statusCode) => {
      const redirect = vi.fn()
      const detail = `Checkout failed with ${statusCode}`
      installCheckoutFetch({
        menuUrl: '/api/bars/demo-bar',
        ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
        getOrders: () => [makeUnpaidOrder()],
        checkoutUrl: '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
        checkoutResponse: () => jsonResponse({ detail }, statusCode),
      })
      renderGuestOrders({
        entry: '/b/demo-bar/orders',
        routePath: '/b/:slug/orders',
        redirect,
      })

      fireEvent.click(await screen.findByRole('button', { name: /^Pay now: / }))

      const alert = await screen.findByRole('alert')
      expect(alert.textContent).toBe(detail)
      expect(redirect).not.toHaveBeenCalled()
    },
  )

  it.each(['javascript:alert(1)', 'stub://checkout/session', '/relative'])(
    'rejects non-http(s) checkout URL %s',
    async (checkoutUrl) => {
      const redirect = vi.fn()
      installCheckoutFetch({
        menuUrl: '/api/bars/demo-bar',
        ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
        getOrders: () => [makeUnpaidOrder()],
        checkoutUrl: '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
        checkoutResponse: () => jsonResponse({ checkout_url: checkoutUrl }),
      })
      renderGuestOrders({
        entry: '/b/demo-bar/orders',
        routePath: '/b/:slug/orders',
        redirect,
      })

      fireEvent.click(await screen.findByRole('button', { name: /^Pay now: / }))

      const alert = await screen.findByRole('alert')
      expect(alert.textContent).toBe('Invalid checkout link')
      expect(redirect).not.toHaveBeenCalled()
    },
  )

  it('refreshes orders after a 404 checkout response', async () => {
    const redirect = vi.fn()
    let orders: unknown[] = [makeUnpaidOrder()]
    const { calls } = installCheckoutFetch({
      menuUrl: '/api/bars/demo-bar',
      ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
      getOrders: () => orders,
      checkoutUrl: '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
      checkoutResponse: () => {
        orders = []
        return jsonResponse({ detail: 'Order not found' }, 404)
      },
    })
    renderGuestOrders({
      entry: '/b/demo-bar/orders',
      routePath: '/b/:slug/orders',
      redirect,
    })

    fireEvent.click(await screen.findByRole('button', { name: /^Pay now: / }))

    expect(await screen.findByText('No orders yet')).toBeTruthy()
    expect(
      calls.filter(
        (call) => call.url === '/api/bars/demo-bar/orders?guest_token=secret-token',
      ),
    ).toHaveLength(2)
    expect(redirect).not.toHaveBeenCalled()
  })

  it('does not redirect after the card unmounts while checkout is in flight', async () => {
    const redirect = vi.fn()
    let finishCheckout:
      | ((response: {
          ok: boolean
          status: number
          json: () => Promise<unknown>
        }) => void)
      | undefined
    installCheckoutFetch({
      menuUrl: '/api/bars/demo-bar',
      ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
      getOrders: () => [makeUnpaidOrder()],
      checkoutUrl: '/api/bars/demo-bar/orders/order-unpaid/checkout-session',
      checkoutResponse: () =>
        new Promise((resolve) => {
          finishCheckout = resolve
        }),
    })
    const { unmount } = renderGuestOrders({
      entry: '/b/demo-bar/orders',
      routePath: '/b/:slug/orders',
      redirect,
    })

    fireEvent.click(await screen.findByRole('button', { name: /^Pay now: / }))
    await waitFor(() => expect(finishCheckout).toBeDefined())
    unmount()
    finishCheckout?.({
      ok: true,
      status: 200,
      json: async () => ({
        checkout_url: 'https://checkout.example/late',
      }),
    })

    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(redirect).not.toHaveBeenCalled()
  })
})

describe('GuestOrdersPage polling failures', () => {
  const RETRY_TEXT = "Couldn't refresh order status — retrying…"
  const HELPER_TEXT = 'Status updates automatically while this page is open'

  type OrdersOutcome =
    | { kind: 'json'; status: number; body: unknown }
    | { kind: 'reject' }

  function installPollFetch({
    menuUrl,
    menuBody,
    ordersUrl,
    nextOrdersOutcome,
  }: {
    menuUrl: string
    menuBody: unknown
    ordersUrl: string
    nextOrdersOutcome: () => OrdersOutcome
  }) {
    let ordersCalls = 0
    const mockFetch = vi.fn((url: string) => {
      if (url === menuUrl) {
        return Promise.resolve({ ok: true, status: 200, json: async () => menuBody })
      }
      if (url === ordersUrl) {
        ordersCalls += 1
        const outcome = nextOrdersOutcome()
        if (outcome.kind === 'reject') {
          return Promise.reject(new Error('network down'))
        }
        return Promise.resolve({
          ok: outcome.status >= 200 && outcome.status < 300,
          status: outcome.status,
          json: async () => outcome.body,
        })
      }
      if (url === '/api/bars/funnel-events') {
        return Promise.resolve({ ok: true, status: 202, json: async () => ({}) })
      }
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    })
    vi.stubGlobal('fetch', mockFetch)
    return { getOrdersCalls: () => ordersCalls }
  }

  async function flushTimers(ms = 0) {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(ms)
    })
  }

  it('shows a retrying status when a poll returns a non-OK response and clears it after recovery', async () => {
    vi.useFakeTimers()
    localStorage.setItem('homebar_guest_token', 'secret-token')
    let outcome: OrdersOutcome = {
      kind: 'json',
      status: 200,
      body: { orders: [makeOrder('order-1', 'preparing')] },
    }
    const { getOrdersCalls } = installPollFetch({
      menuUrl: '/api/bars/demo-bar',
      menuBody: menuPayload,
      ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
      nextOrdersOutcome: () => outcome,
    })
    renderOrders()
    await flushTimers()

    expect(screen.getByRole('heading', { level: 1, name: 'Your orders' })).toBeTruthy()
    expect(screen.getByText('Preparing')).toBeTruthy()
    expect(screen.getByText(HELPER_TEXT)).toBeTruthy()
    expect(screen.queryByText(RETRY_TEXT)).toBeNull()
    expect(getOrdersCalls()).toBe(1)

    outcome = { kind: 'json', status: 503, body: { detail: 'Service unavailable' } }
    await flushTimers(3000)
    const retry = screen.getByText(RETRY_TEXT)
    expect(retry.getAttribute('role')).toBe('status')
    expect(retry.getAttribute('aria-live')).toBe('polite')
    expect(retry.classList.contains('orders-poll-error')).toBe(true)
    expect(screen.queryByText(HELPER_TEXT)).toBeNull()
    expect(screen.getByText('Preparing')).toBeTruthy()
    expect(screen.queryByText('Service unavailable')).toBeNull()
    expect(getOrdersCalls()).toBe(2)

    await flushTimers(3000)
    expect(getOrdersCalls()).toBe(3)
    expect(screen.getByText(RETRY_TEXT)).toBeTruthy()
    expect(screen.queryByText(HELPER_TEXT)).toBeNull()

    outcome = {
      kind: 'json',
      status: 200,
      body: { orders: [makeOrder('order-1', 'ready')] },
    }
    await flushTimers(3000)
    expect(screen.queryByText(RETRY_TEXT)).toBeNull()
    expect(screen.getByText('Ready')).toBeTruthy()
    expect(screen.getByText(HELPER_TEXT)).toBeTruthy()
    expect(getOrdersCalls()).toBe(4)
  })

  it('shows the retrying status when a poll fails at the network level', async () => {
    vi.useFakeTimers()
    localStorage.setItem('homebar_guest_token', 'secret-token')
    let reject = false
    const { getOrdersCalls } = installPollFetch({
      menuUrl: '/api/bars/demo-bar',
      menuBody: menuPayload,
      ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
      nextOrdersOutcome: () =>
        reject
          ? { kind: 'reject' }
          : {
              kind: 'json',
              status: 200,
              body: { orders: [makeOrder('order-1', 'preparing')] },
            },
    })
    renderOrders()
    await flushTimers()

    expect(screen.getByText(HELPER_TEXT)).toBeTruthy()
    reject = true
    await flushTimers(3000)

    const retry = screen.getByText(RETRY_TEXT)
    expect(retry.getAttribute('role')).toBe('status')
    expect(screen.queryByText(HELPER_TEXT)).toBeNull()
    expect(getOrdersCalls()).toBe(2)
  })

  it('keeps the ready view and retrying status on a bar-mode 404 poll', async () => {
    vi.useFakeTimers()
    localStorage.setItem('homebar_guest_token', 'secret-token')
    let notFound = false
    const { getOrdersCalls } = installPollFetch({
      menuUrl: '/api/bars/demo-bar',
      menuBody: menuPayload,
      ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
      nextOrdersOutcome: () =>
        notFound
          ? { kind: 'json', status: 404, body: { detail: 'Bar not found' } }
          : {
              kind: 'json',
              status: 200,
              body: { orders: [makeOrder('order-1', 'preparing')] },
            },
    })
    renderOrders()
    await flushTimers()

    notFound = true
    await flushTimers(3000)

    expect(screen.getByRole('heading', { level: 1, name: 'Your orders' })).toBeTruthy()
    expect(
      screen.queryByRole('heading', { level: 1, name: 'Restaurant not found' }),
    ).toBeNull()
    expect(screen.getByText(RETRY_TEXT)).toBeTruthy()
    expect(screen.queryByText(HELPER_TEXT)).toBeNull()

    await flushTimers(3000)
    expect(getOrdersCalls()).toBe(3)
    expect(screen.getByText(RETRY_TEXT)).toBeTruthy()
  })

  it.each([404, 410])(
    'stops polling and shows Table unavailable when a table-mode poll returns %i',
    async (statusCode) => {
      vi.useFakeTimers()
      localStorage.setItem('homebar_guest_token', 'secret-token')
      let expired = false
      const { getOrdersCalls } = installPollFetch({
        menuUrl: '/api/bars/_tables/table-token',
        menuBody: {
          bar: menuPayload.bar,
          table: { id: 'table-4', label: '4' },
        },
        ordersUrl: '/api/bars/_tables/table-token/orders?guest_token=secret-token',
        nextOrdersOutcome: () =>
          expired
            ? {
                kind: 'json',
                status: statusCode,
                body: { detail: 'Table unavailable' },
              }
            : {
                kind: 'json',
                status: 200,
                body: { orders: [makeOrder('order-1', 'preparing')] },
              },
      })
      render(
        <MemoryRouter initialEntries={['/t/table-token/orders']}>
          <Routes>
            <Route path="/t/:qrToken/orders" element={<GuestOrdersPage />} />
          </Routes>
        </MemoryRouter>,
      )
      await flushTimers()

      expect(screen.getByRole('heading', { level: 1, name: 'Your orders' })).toBeTruthy()
      expect(getOrdersCalls()).toBe(1)

      expired = true
      await flushTimers(3000)

      expect(
        screen.getByRole('heading', { level: 1, name: 'Table unavailable' }),
      ).toBeTruthy()
      expect(screen.queryByText(RETRY_TEXT)).toBeNull()
      expect(screen.queryByText('Preparing')).toBeNull()
      expect(screen.queryByLabelText('Restaurant link or slug')).toBeNull()
      expect(screen.queryByRole('button', { name: 'Open menu' })).toBeNull()
      const callsAtNotFound = getOrdersCalls()
      expect(callsAtNotFound).toBe(2)

      await flushTimers(12000)
      expect(getOrdersCalls()).toBe(callsAtNotFound)
    },
  )

  it('shows no poll status after a fully successful load and poll', async () => {
    vi.useFakeTimers()
    localStorage.setItem('homebar_guest_token', 'secret-token')
    let polls = 0
    const { getOrdersCalls } = installPollFetch({
      menuUrl: '/api/bars/demo-bar',
      menuBody: menuPayload,
      ordersUrl: '/api/bars/demo-bar/orders?guest_token=secret-token',
      nextOrdersOutcome: () => {
        polls += 1
        return {
          kind: 'json',
          status: 200,
          body: {
            orders: [makeOrder('order-1', polls > 1 ? 'ready' : 'preparing')],
          },
        }
      },
    })
    renderOrders()
    await flushTimers()
    await flushTimers(3000)

    expect(getOrdersCalls()).toBe(2)
    expect(screen.getByText('Ready')).toBeTruthy()
    expect(screen.queryByText(RETRY_TEXT)).toBeNull()
    expect(document.querySelector('.orders-poll-error')).toBeNull()
    expect(screen.getByText(HELPER_TEXT)).toBeTruthy()
  })
})
