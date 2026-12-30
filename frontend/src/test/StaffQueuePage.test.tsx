import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import StaffQueuePage from '../pages/StaffQueuePage'

const mePayload = {
  bar: {
    id: 'demo-bar',
    slug: 'demo-bar',
    name: 'The Home Bar',
    tagline: 'Cocktails, cold beer, good company',
    currency: 'USD',
    payments_enabled: false,
  },
  role: 'bartender',
  label: 'Demo bartender',
}

const menuPayload = {
  bar: {
    slug: 'demo-bar',
    name: 'The Home Bar',
    tagline: 'Cocktails, cold beer, good company',
    currency: 'USD',
    payments_enabled: false,
  },
  categories: [
    { id: 'cat-classics', name: 'Classics', sort_order: 0 },
    { id: 'cat-beer-wine', name: 'Beer & Wine', sort_order: 1 },
  ],
  drinks: [
    {
      id: 'drink-negroni',
      category_id: 'cat-classics',
      name: 'Negroni',
      description: 'Gin, Campari, sweet vermouth',
      price_cents: 1200,
      image_url: null,
      is_available: true,
      sort_order: 0,
    },
    {
      id: 'drink-margarita',
      category_id: 'cat-classics',
      name: 'Margarita',
      description: 'Tequila, lime, orange liqueur',
      price_cents: 1100,
      image_url: null,
      is_available: true,
      sort_order: 1,
    },
    {
      id: 'drink-house-lager',
      category_id: 'cat-beer-wine',
      name: 'House Lager',
      description: 'Crisp local lager',
      price_cents: 600,
      image_url: null,
      is_available: false,
      sort_order: 0,
    },
    {
      id: 'drink-sparkling-water',
      category_id: 'cat-beer-wine',
      name: 'Sparkling Water',
      description: 'Lime, no alcohol',
      price_cents: 0,
      image_url: null,
      is_available: true,
      sort_order: 1,
    },
    {
      id: 'drink-house-special',
      category_id: null,
      name: 'House Special',
      description: 'Bartender choice',
      price_cents: 1500,
      image_url: null,
      is_available: true,
      sort_order: 0,
    },
  ],
}

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  }
}

function createOrder(overrides: Record<string, unknown> = {}) {
  return {
    id: 'order-walkup',
    guest_name: 'Walk-up Guest',
    status: 'pending',
    payment_status: 'not_required',
    total_cents: 2200,
    note: '',
    created_at: '2026-12-21T10:00:00Z',
    updated_at: '2026-12-21T10:00:00Z',
    items: [
      {
        id: 'item-margarita',
        drink_id: 'drink-margarita',
        drink_name: 'Margarita',
        unit_price_cents: 1100,
        quantity: 2,
        note: '',
      },
    ],
    ...overrides,
  }
}

type Call = { url: string; method: string; body?: string }

function installFetch(
  handler: (
    url: string,
    method: string,
    body?: string,
  ) =>
    | ReturnType<typeof jsonResponse>
    | Promise<ReturnType<typeof jsonResponse>>,
) {
  const calls: Call[] = []
  const mockFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = (init?.method ?? 'GET').toUpperCase()
    const body = typeof init?.body === 'string' ? init.body : undefined
    calls.push({ url, method, body })
    return handler(url, method, body)
  })
  vi.stubGlobal('fetch', mockFetch)
  return { mockFetch, calls }
}

function renderPage() {
  return render(
    <MemoryRouter>
      <StaffQueuePage />
    </MemoryRouter>,
  )
}

async function expectStatusText(text: string) {
  await waitFor(() => {
    expect(screen.getByRole('status').textContent).toBe(text)
  })
}

function expectSignedOutGuard() {
  expect(screen.getByRole('alert').textContent).toBe('Sign in as staff or admin to continue.')
  expect(screen.getByRole('link', { name: 'Staff sign in' }).getAttribute('href')).toBe('/staff')
  expect(screen.getByRole('link', { name: 'Host log in' }).getAttribute('href')).toBe('/login')
}

describe('StaffQueuePage header navigation', () => {
  it('shows a Menu link to the menu manager in the queue header', async () => {
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const link = await screen.findByRole('link', { name: 'Menu' })
    expect(link.getAttribute('href')).toBe('/staff/menu')
    const header = document.querySelector('.queue-header')
    expect(header?.contains(link)).toBe(true)
  })

  it('shows a Back to admin link for admin sessions in the queue header', async () => {
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse({ ...mePayload, role: 'admin' })
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const adminLink = await screen.findByRole('link', { name: 'Back to admin' })
    expect(adminLink.getAttribute('href')).toBe('/admin')
    const header = document.querySelector('.queue-header')
    expect(header?.contains(adminLink)).toBe(true)
    expect(screen.getByRole('link', { name: 'Menu' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'New walk-up order' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Sign out' })).toBeTruthy()
  })

  it('does not show Back to admin for a staff session', async () => {
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await screen.findByRole('link', { name: 'Menu' })
    expect(screen.queryByRole('link', { name: 'Back to admin' })).toBeNull()
  })
})

function renderSignOutPage() {
  return render(
    <MemoryRouter initialEntries={['/staff/queue']}>
      <Routes>
        <Route path="/staff/queue" element={<StaffQueuePage />} />
        <Route path="/staff" element={<h1>Staff sign in</h1>} />
        <Route path="/login" element={<h1>Log in</h1>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('StaffQueuePage sign out', () => {
  it('signs out an admin session via the admin logout endpoint', async () => {
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse({ ...mePayload, role: 'admin' })
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      if (url === '/api/auth/logout' && method === 'POST') return jsonResponse(null, 204)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderSignOutPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }))
    await screen.findByRole('heading', { name: 'Log in' })

    expect(calls).toContainEqual({ url: '/api/auth/logout', method: 'POST', body: undefined })
    expect(calls.some((call) => call.url === '/api/staff/session')).toBe(false)
  })

  it('signs out a staff session via the staff session endpoint', async () => {
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      if (url === '/api/staff/session' && method === 'DELETE') return jsonResponse(null, 204)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderSignOutPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }))
    await screen.findByRole('heading', { name: 'Staff sign in' })

    expect(calls).toContainEqual({ url: '/api/staff/session', method: 'DELETE', body: undefined })
    expect(calls.some((call) => call.url === '/api/auth/logout')).toBe(false)
  })

  it('navigates to the role-appropriate page when sign-out fails', async () => {
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse({ ...mePayload, role: 'admin' })
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      if (url === '/api/auth/logout' && method === 'POST') throw new Error('network down')
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    const first = renderSignOutPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }))
    await screen.findByRole('heading', { name: 'Log in' })
    first.unmount()

    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      if (url === '/api/staff/session' && method === 'DELETE') throw new Error('network down')
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderSignOutPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Sign out' }))
    await screen.findByRole('heading', { name: 'Staff sign in' })
  })
})

describe('StaffQueuePage auth and headings', () => {
  it('renders a heading and only checks auth when signed out', async () => {
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse({ detail: 'Not authenticated' }, 401)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Staff sign in required' }),
    ).toBeTruthy()
    expectSignedOutGuard()
    expect(calls.filter((call) => call.method === 'GET')).toEqual([
      { url: '/api/staff/me', method: 'GET', body: undefined },
    ])
  })

  it('renders the order queue heading on load errors without fetching orders', async () => {
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse({ detail: 'Server error' }, 500)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Order queue' }),
    ).toBeTruthy()
    expect(screen.getByRole('alert').textContent).toBe('Could not load queue')
    expect(calls.some((call) => call.url === '/api/staff/orders')).toBe(false)
  })

  it('retries the auth and queue load after a 500 load error', async () => {
    let meCalls = 0
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') {
        meCalls += 1
        if (meCalls === 1) return jsonResponse({ detail: 'Server error' }, 500)
        return jsonResponse(mePayload)
      }
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Order queue' }),
    ).toBeTruthy()
    expect(await screen.findByRole('alert')).toHaveProperty('textContent', 'Could not load queue')
    const retry = screen.getByRole('button', { name: 'Retry' })
    expect(calls.some((call) => call.url === '/api/staff/orders')).toBe(false)

    fireEvent.click(retry)
    expect(await screen.findByText('No active orders')).toBeTruthy()
    expect(
      calls.filter((call) => call.method === 'GET' && call.url === '/api/staff/me'),
    ).toHaveLength(2)
    expect(
      calls.filter((call) => call.method === 'GET' && call.url === '/api/staff/orders'),
    ).toHaveLength(1)
  })

  it('recovers after a network error on the queue load', async () => {
    let meCalls = 0
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') {
        meCalls += 1
        if (meCalls === 1) throw new Error('network down')
        return jsonResponse(mePayload)
      }
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const retry = await screen.findByRole('button', { name: 'Retry' })
    fireEvent.click(retry)
    expect(await screen.findByText('No active orders')).toBeTruthy()
    expect(
      calls.filter((call) => call.method === 'GET' && call.url === '/api/staff/me'),
    ).toHaveLength(2)
  })

  it('retries both auth and orders when the orders request fails', async () => {
    let orderCalls = 0
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        orderCalls += 1
        if (orderCalls === 1) return jsonResponse({ detail: 'Server error' }, 500)
        return jsonResponse({ orders: [] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    expect(await screen.findByRole('alert')).toHaveProperty('textContent', 'Could not load queue')
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('No active orders')).toBeTruthy()
    expect(
      calls.filter((call) => call.method === 'GET' && call.url === '/api/staff/me'),
    ).toHaveLength(2)
    expect(
      calls.filter((call) => call.method === 'GET' && call.url === '/api/staff/orders'),
    ).toHaveLength(2)
  })

  it('shows the signed-out state when retry auth returns 401', async () => {
    let meCalls = 0
    installFetch((url, method) => {
      if (url === '/api/staff/me') {
        meCalls += 1
        if (meCalls === 1) return jsonResponse({ detail: 'Server error' }, 500)
        return jsonResponse({ detail: 'Not authenticated' }, 401)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
    expect(
      await screen.findByRole('heading', { level: 1, name: 'Staff sign in required' }),
    ).toBeTruthy()
    expectSignedOutGuard()
  })

  it('keeps the Retry button visible when a retry fails again', async () => {
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse({ detail: 'Server error' }, 500)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
    await waitFor(() => {
      expect(
        calls.filter((call) => call.method === 'GET' && call.url === '/api/staff/me'),
      ).toHaveLength(2)
    })
    expect(await screen.findByRole('alert')).toHaveProperty('textContent', 'Could not load queue')
    expect(screen.getByRole('button', { name: 'Retry' })).toBeTruthy()
    expect(calls.some((call) => call.url === '/api/staff/orders')).toBe(false)
  })
})

describe('StaffQueuePage auth loading and timeout', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('shows an auth-neutral loading state with a recovery link while auth is pending', async () => {
    installFetch((url, method) => {
      if (url === '/api/staff/me') return new Promise<never>(() => {})
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()

    expect(
      screen.getByRole('heading', { level: 1, name: 'Checking sign-in…' }),
    ).toBeTruthy()
    expect(document.title).toBe('Checking sign-in — Opentap')
    expect(screen.getByText('Loading queue…')).toBeTruthy()
    expect(screen.queryByRole('heading', { name: 'Order queue' })).toBeNull()
    const link = screen.getByRole('link', { name: 'Staff sign in' })
    expect(link.getAttribute('href')).toBe('/staff')
    expect(link.classList.contains('queue-menu-link')).toBe(true)
    expect(link.closest('.queue-header-actions')).toBeTruthy()
    expect(screen.queryByRole('link', { name: 'Menu' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'New walk-up order' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Sign out' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Feedback' })).toBeNull()
  })

  it('switches to the error/retry state when the auth check times out', async () => {
    vi.useFakeTimers()
    let releaseMe!: (value: ReturnType<typeof jsonResponse>) => void
    const pendingMe = new Promise<ReturnType<typeof jsonResponse>>((resolve) => {
      releaseMe = resolve
    })
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return pendingMe
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    expect(
      screen.getByRole('heading', { level: 1, name: 'Checking sign-in…' }),
    ).toBeTruthy()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })

    expect(screen.getByRole('heading', { level: 1, name: 'Order queue' })).toBeTruthy()
    expect(document.title).toBe('Order queue — Opentap')
    expect(screen.getByRole('alert').textContent).toBe('Could not load queue')
    expect(screen.getByRole('button', { name: 'Retry' })).toBeTruthy()
    expect(calls.some((call) => call.url === '/api/staff/orders')).toBe(false)

    releaseMe(jsonResponse(mePayload))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(screen.getByRole('heading', { level: 1, name: 'Order queue' })).toBeTruthy()
    expect(screen.getByRole('alert').textContent).toBe('Could not load queue')
    expect(calls.some((call) => call.url === '/api/staff/orders')).toBe(false)
  })

  it('retries after a timed-out auth check', async () => {
    vi.useFakeTimers()
    let meCalls = 0
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') {
        meCalls += 1
        if (meCalls === 1) return new Promise<never>(() => {})
        return jsonResponse({ detail: 'Not authenticated' }, 401)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    const signedOutRender = renderPage()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(
      screen.getByRole('heading', { level: 1, name: 'Checking sign-in…' }),
    ).toBeTruthy()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })

    expect(
      screen.getByRole('heading', { level: 1, name: 'Staff sign in required' }),
    ).toBeTruthy()
    expect(document.title).toBe('Staff sign in required — Opentap')
    expectSignedOutGuard()
    expect(calls.filter((call) => call.url === '/api/staff/me')).toHaveLength(2)
    signedOutRender.unmount()

    let readyMeCalls = 0
    const readyCalls = installFetch((url, method) => {
      if (url === '/api/staff/me') {
        readyMeCalls += 1
        if (readyMeCalls === 1) return new Promise<never>(() => {})
        return jsonResponse(mePayload)
      }
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    }).calls

    renderPage()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10_000)
    })
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(
      screen.getByRole('heading', { level: 1, name: 'Checking sign-in…' }),
    ).toBeTruthy()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })

    expect(screen.getByRole('heading', { level: 1, name: 'Order queue' })).toBeTruthy()
    expect(document.title).toBe('Order queue — Opentap')
    expect(screen.getByText('No active orders')).toBeTruthy()
    expect(readyCalls.filter((call) => call.url === '/api/staff/me')).toHaveLength(2)
    expect(
      readyCalls.filter(
        (call) => call.url === '/api/staff/orders' && call.method === 'GET',
      ),
    ).toHaveLength(1)
  })
})

describe('StaffQueuePage note labels', () => {
  it('labels order and item notes so they cannot be misattributed', async () => {
    const order = createOrder({
      id: 'order-group',
      guest_name: 'Group Guest',
      note: 'No ice on the Negroni',
      items: [
        {
          id: 'item-negroni',
          drink_id: 'drink-negroni',
          drink_name: 'Negroni',
          unit_price_cents: 1200,
          quantity: 1,
          note: 'extra orange',
        },
        {
          id: 'item-margarita',
          drink_id: 'drink-margarita',
          drink_name: 'Margarita',
          unit_price_cents: 1100,
          quantity: 1,
          note: '',
        },
        {
          id: 'item-old-fashioned',
          drink_id: 'drink-old-fashioned',
          drink_name: 'Old Fashioned',
          unit_price_cents: 1300,
          quantity: 1,
          note: '',
        },
      ],
    })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [order] })
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const card = (await screen.findByText('Group Guest')).closest('li')
    expect(card).toBeTruthy()

    const items = Array.from(card?.querySelectorAll<HTMLElement>('.queue-item') ?? [])
    const negroni = items.find((item) => item.textContent?.includes('Negroni'))
    const margarita = items.find((item) => item.textContent?.includes('Margarita'))
    const oldFashioned = items.find((item) => item.textContent?.includes('Old Fashioned'))

    expect(negroni?.querySelector('.queue-item-note')?.textContent).toBe('Note: extra orange')
    expect(margarita?.querySelector('.queue-item-note')).toBeNull()
    expect(oldFashioned?.querySelector('.queue-item-note')).toBeNull()
    expect(card?.querySelector('.queue-note')?.textContent).toBe('Note: No ice on the Negroni')
    expect(card?.querySelector('.queue-item .queue-note')).toBeNull()
  })
})

describe('StaffQueuePage polling lifecycle', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('stops polling after a mid-session 401 on the queue refresh', async () => {
    vi.useFakeTimers()
    let ordersCalls = 0
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        ordersCalls += 1
        if (ordersCalls === 1) return jsonResponse({ orders: [] })
        return jsonResponse({ detail: 'Not authenticated' }, 401)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(screen.getByRole('heading', { level: 1, name: 'Order queue' })).toBeTruthy()
    expect(ordersCalls).toBe(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000)
    })
    expect(
      screen.getByRole('heading', { level: 1, name: 'Staff sign in required' }),
    ).toBeTruthy()
    const ordersAfterSignOut = calls.filter(
      (call) => call.method === 'GET' && call.url === '/api/staff/orders',
    ).length
    expect(ordersAfterSignOut).toBe(2)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(9000)
    })
    const ordersLater = calls.filter(
      (call) => call.method === 'GET' && call.url === '/api/staff/orders',
    ).length
    expect(ordersLater).toBe(ordersAfterSignOut)
  })

  it('stops polling after a 401 on an order status update', async () => {
    vi.useFakeTimers()
    const order = createOrder()
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [order] })
      }
      if (url === `/api/staff/orders/${order.id}` && method === 'PATCH') {
        return jsonResponse({ detail: 'Not authenticated' }, 401)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    fireEvent.click(screen.getByRole('button', { name: 'Accept order for Walk-up Guest' }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    expect(
      screen.getByRole('heading', { level: 1, name: 'Staff sign in required' }),
    ).toBeTruthy()
    const getOrders = () =>
      calls.filter((call) => call.method === 'GET' && call.url === '/api/staff/orders').length
    const before = getOrders()
    expect(before).toBe(1)

    await act(async () => {
      await vi.advanceTimersByTimeAsync(9000)
    })
    expect(getOrders()).toBe(before)
  })

  it('gives repeated order action buttons distinct accessible names', async () => {
    const alex = createOrder({ id: 'order-alex', guest_name: 'Alex' })
    const sam = createOrder({ id: 'order-sam', guest_name: 'Sam' })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [alex, sam] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()

    const acceptAlex = await screen.findByRole('button', { name: 'Accept order for Alex' })
    const cancelAlex = screen.getByRole('button', { name: 'Cancel order for Alex' })
    const acceptSam = screen.getByRole('button', { name: 'Accept order for Sam' })
    const cancelSam = screen.getByRole('button', { name: 'Cancel order for Sam' })

    expect(acceptAlex.textContent).toBe('Accept')
    expect(cancelAlex.textContent).toBe('Cancel')
    expect(acceptSam.textContent).toBe('Accept')
    expect(cancelSam.textContent).toBe('Cancel')

    const acceptLabels = [acceptAlex, acceptSam].map((button) => button.getAttribute('aria-label'))
    expect(new Set(acceptLabels).size).toBe(2)
  })
})

describe('StaffQueuePage cancel confirmation', () => {
  it('asks for confirmation before cancelling and keeps the order when dismissed', async () => {
    const order = createOrder()
    const confirm = vi.fn(() => false)
    vi.stubGlobal('confirm', confirm)
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [order] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const cancel = await screen.findByRole('button', { name: 'Cancel order for Walk-up Guest' })
    fireEvent.click(cancel)

    expect(confirm).toHaveBeenCalledTimes(1)
    expect(confirm).toHaveBeenCalledWith('Cancel order for Walk-up Guest?')
    expect(calls.filter((call) => call.method === 'PATCH')).toHaveLength(0)
    expect(screen.getByRole('heading', { level: 2, name: 'Walk-up Guest' })).toBeTruthy()
    expect((cancel as HTMLButtonElement).disabled).toBe(false)
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('cancels the order after the confirmation is accepted', async () => {
    const order = createOrder()
    let current = order
    const confirm = vi.fn(() => true)
    vi.stubGlobal('confirm', confirm)
    const { calls } = installFetch((url, method, body) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: current.status === 'cancelled' ? [] : [current] })
      }
      if (url === `/api/staff/orders/${order.id}` && method === 'PATCH') {
        const target = (JSON.parse(body ?? '{}') as { status: string }).status
        current = { ...current, status: target }
        return jsonResponse(current)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(
      await screen.findByRole('button', { name: 'Cancel order for Walk-up Guest' }),
    )
    expect(confirm).toHaveBeenCalledWith('Cancel order for Walk-up Guest?')

    await waitFor(() => {
      expect(screen.queryByText('Walk-up Guest')).toBeNull()
    })
    const patches = calls.filter((call) => call.method === 'PATCH')
    expect(patches).toHaveLength(1)
    expect(JSON.parse(patches[0].body ?? '{}')).toEqual({ status: 'cancelled' })
  })

  it('keeps forward actions one-tap without calling confirm', async () => {
    const order = createOrder()
    let current = order
    const confirm = vi.fn(() => false)
    vi.stubGlobal('confirm', confirm)
    installFetch((url, method, body) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({
          orders: current.status === 'served' ? [] : [current],
        })
      }
      if (url === `/api/staff/orders/${order.id}` && method === 'PATCH') {
        const target = (JSON.parse(body ?? '{}') as { status: string }).status
        current = { ...current, status: target }
        return jsonResponse(current)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(
      await screen.findByRole('button', { name: 'Accept order for Walk-up Guest' }),
    )
    fireEvent.click(
      await screen.findByRole('button', { name: 'Start preparing order for Walk-up Guest' }),
    )
    fireEvent.click(
      await screen.findByRole('button', { name: 'Mark ready order for Walk-up Guest' }),
    )
    fireEvent.click(
      await screen.findByRole('button', { name: 'Mark served order for Walk-up Guest' }),
    )

    await waitFor(() => {
      expect(screen.queryByText('Walk-up Guest')).toBeNull()
    })
    expect(confirm).not.toHaveBeenCalled()
  })

  it('includes the disambiguated label in the cancellation prompt for duplicate names', async () => {
    const rileyIsoA = '2026-12-26T03:31:47Z'
    const rileyIsoB = '2026-12-26T03:32:14Z'
    const rileyA = createOrder({ id: 'riley-a', guest_name: 'Riley', created_at: rileyIsoA })
    const rileyB = createOrder({ id: 'riley-b', guest_name: 'Riley', created_at: rileyIsoB })
    const confirm = vi.fn(() => false)
    vi.stubGlobal('confirm', confirm)
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [rileyA, rileyB] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(
      await screen.findByRole('button', {
        name: `Cancel order for Riley placed ${localTime(rileyIsoA)}`,
      }),
    )

    expect(confirm).toHaveBeenCalledWith(
      `Cancel order for Riley placed ${localTime(rileyIsoA)}?`,
    )
  })
})

function localTime(iso: string) {
  return new Date(iso).toLocaleString()
}

function visibleHeadingText(heading: HTMLElement) {
  const hidden = heading.querySelector('.visually-hidden')
  return Array.from(heading.childNodes)
    .filter((node) => node !== hidden)
    .map((node) => node.textContent ?? '')
    .join('')
    .trim()
}

describe('StaffQueuePage duplicate-name heading and action names', () => {
  it('disambiguates same-name and unnamed queue cards', async () => {
    const rileyIsoA = '2026-12-26T03:31:47Z'
    const rileyIsoB = '2026-12-26T03:32:14Z'
    const guestIsoA = '2026-12-26T03:33:00Z'
    const guestIsoB = '2026-12-26T03:34:00Z'
    const tiedIso = '2026-12-26T03:35:00Z'
    const rileyA = createOrder({
      id: 'riley-order-a',
      guest_name: 'Riley',
      created_at: rileyIsoA,
    })
    const rileyB = createOrder({
      id: 'riley-order-b',
      guest_name: 'Riley',
      created_at: rileyIsoB,
    })
    const guestA = createOrder({ id: 'guest-order-a', guest_name: '', created_at: guestIsoA })
    const guestB = createOrder({
      id: 'guest-order-b',
      guest_name: '   ',
      created_at: guestIsoB,
    })
    const tiedA = createOrder({
      id: 'abcdef123456',
      guest_name: 'Tied',
      created_at: tiedIso,
    })
    const tiedB = createOrder({
      id: 'fedcba654321',
      guest_name: 'Tied',
      created_at: tiedIso,
    })
    const unique = createOrder({
      id: 'unique-order',
      guest_name: 'Alex',
      created_at: tiedIso,
    })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [rileyA, rileyB, guestA, guestB, tiedA, tiedB, unique] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()

    const rileyHeadingA = await screen.findByRole('heading', {
      level: 2,
      name: `Riley placed ${localTime(rileyIsoA)}`,
    })
    const rileyHeadingB = screen.getByRole('heading', {
      level: 2,
      name: `Riley placed ${localTime(rileyIsoB)}`,
    })
    expect(rileyHeadingA.textContent).not.toBe(rileyHeadingB.textContent)
    expect(visibleHeadingText(rileyHeadingA)).toBe('Riley')
    expect(visibleHeadingText(rileyHeadingB)).toBe('Riley')
    const rileyCardA = rileyHeadingA.closest('li')
    const rileyCardB = rileyHeadingB.closest('li')
    expect(rileyCardA?.querySelectorAll('time')).toHaveLength(1)
    expect(rileyCardB?.querySelectorAll('time')).toHaveLength(1)
    expect(rileyCardA?.querySelector('time')?.textContent).toBe(localTime(rileyIsoA))
    expect(rileyCardB?.querySelector('time')?.textContent).toBe(localTime(rileyIsoB))

    const acceptRileyA = screen.getByRole('button', {
      name: `Accept order for Riley placed ${localTime(rileyIsoA)}`,
    })
    const cancelRileyA = screen.getByRole('button', {
      name: `Cancel order for Riley placed ${localTime(rileyIsoA)}`,
    })
    const acceptRileyB = screen.getByRole('button', {
      name: `Accept order for Riley placed ${localTime(rileyIsoB)}`,
    })
    expect(acceptRileyA.textContent).toBe('Accept')
    expect(cancelRileyA.textContent).toBe('Cancel')
    expect(acceptRileyB.textContent).toBe('Accept')
    expect(
      new Set(
        [acceptRileyA, acceptRileyB].map((button) => button.getAttribute('aria-label')),
      ).size,
    ).toBe(2)

    const guestHeadingA = screen.getByRole('heading', {
      level: 2,
      name: `Guest placed ${localTime(guestIsoA)}`,
    })
    const guestHeadingB = screen.getByRole('heading', {
      level: 2,
      name: `Guest placed ${localTime(guestIsoB)}`,
    })
    expect(visibleHeadingText(guestHeadingA)).toBe('Guest')
    expect(visibleHeadingText(guestHeadingB)).toBe('Guest')
    expect(guestHeadingA.closest('li')?.querySelectorAll('time')).toHaveLength(1)
    expect(guestHeadingB.closest('li')?.querySelectorAll('time')).toHaveLength(1)
    const acceptGuestA = screen.getByRole('button', {
      name: `Accept order for Guest placed ${localTime(guestIsoA)}`,
    })
    const acceptGuestB = screen.getByRole('button', {
      name: `Accept order for Guest placed ${localTime(guestIsoB)}`,
    })
    expect(acceptGuestA.textContent).toBe('Accept')
    expect(acceptGuestB.textContent).toBe('Accept')
    expect(acceptGuestA.getAttribute('aria-label')).not.toBe(
      acceptGuestB.getAttribute('aria-label'),
    )

    const tiedHeadingA = screen.getByRole('heading', {
      level: 2,
      name: `Tied placed ${localTime(tiedIso)} #abcdef`,
    })
    const tiedHeadingB = screen.getByRole('heading', {
      level: 2,
      name: `Tied placed ${localTime(tiedIso)} #fedcba`,
    })
    expect(visibleHeadingText(tiedHeadingA)).toBe('Tied')
    expect(visibleHeadingText(tiedHeadingB)).toBe('Tied')
    const acceptTiedA = screen.getByRole('button', {
      name: `Accept order for Tied placed ${localTime(tiedIso)} #abcdef`,
    })
    const acceptTiedB = screen.getByRole('button', {
      name: `Accept order for Tied placed ${localTime(tiedIso)} #fedcba`,
    })
    expect(acceptTiedA.getAttribute('aria-label')).not.toBe(
      acceptTiedB.getAttribute('aria-label'),
    )

    const uniqueHeading = screen.getByRole('heading', { level: 2, name: 'Alex' })
    expect(uniqueHeading.textContent).toBe('Alex')
    expect(uniqueHeading.querySelector('.visually-hidden')).toBeNull()
    expect(screen.getByRole('button', { name: 'Accept order for Alex' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Cancel order for Alex' })).toBeTruthy()
  })

  it('hides the duplicate visible timestamp from assistive tech on same-name cards only', async () => {
    const rileyIsoA = '2026-12-26T03:31:47Z'
    const rileyIsoB = '2026-12-26T03:32:14Z'
    const alexIso = '2026-12-26T03:33:00Z'
    const rileyA = createOrder({
      id: 'riley-order-a',
      guest_name: 'Riley',
      created_at: rileyIsoA,
    })
    const rileyB = createOrder({
      id: 'riley-order-b',
      guest_name: 'Riley',
      created_at: rileyIsoB,
    })
    const alex = createOrder({
      id: 'alex-order',
      guest_name: 'Alex',
      created_at: alexIso,
    })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [rileyA, rileyB, alex] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()

    const rileyHeadingA = await screen.findByRole('heading', {
      level: 2,
      name: `Riley placed ${localTime(rileyIsoA)}`,
    })
    const rileyHeadingB = screen.getByRole('heading', {
      level: 2,
      name: `Riley placed ${localTime(rileyIsoB)}`,
    })
    const rileyTimeA = rileyHeadingA.closest('li')?.querySelector('time')
    const rileyTimeB = rileyHeadingB.closest('li')?.querySelector('time')
    expect(rileyTimeA?.textContent).toBe(localTime(rileyIsoA))
    expect(rileyTimeB?.textContent).toBe(localTime(rileyIsoB))
    expect(rileyTimeA?.getAttribute('aria-hidden')).toBe('true')
    expect(rileyTimeB?.getAttribute('aria-hidden')).toBe('true')
    expect(
      screen.getByRole('button', { name: `Accept order for Riley placed ${localTime(rileyIsoA)}` }),
    ).toBeTruthy()
    expect(
      screen.getByRole('button', { name: `Cancel order for Riley placed ${localTime(rileyIsoA)}` }),
    ).toBeTruthy()

    const alexHeading = screen.getByRole('heading', { level: 2, name: 'Alex' })
    const alexTime = alexHeading.closest('li')?.querySelector('time')
    expect(alexTime?.textContent).toBe(localTime(alexIso))
    expect(alexTime?.hasAttribute('aria-hidden')).toBe(false)
    expect(screen.getByRole('button', { name: 'Accept order for Alex' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Cancel order for Alex' })).toBeTruthy()
  })
})

describe('StaffQueuePage walk-up order form', () => {
  const originalScrollIntoView = Element.prototype.scrollIntoView
  const scrolled: Array<{ element: Element; options: unknown }> = []
  let scrollSpy: ReturnType<typeof vi.fn>

  beforeEach(() => {
    scrolled.length = 0
    scrollSpy = vi.fn(function (this: Element, options?: unknown) {
      scrolled.push({ element: this, options })
    })
    Element.prototype.scrollIntoView = scrollSpy as unknown as typeof Element.prototype.scrollIntoView
  })

  afterEach(() => {
    vi.useRealTimers()
    if (originalScrollIntoView) {
      Element.prototype.scrollIntoView = originalScrollIntoView
    } else {
      Reflect.deleteProperty(Element.prototype, 'scrollIntoView')
    }
  })

  async function submitWalkUp() {
    fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
      target: { value: '2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
  }

  it('opens the walk-up form and only lists available drinks', async () => {
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const toggle = await screen.findByRole('button', { name: 'New walk-up order' })
    expect(toggle.getAttribute('aria-expanded')).toBe('false')
    expect(toggle.getAttribute('aria-controls')).toBe('walkup-panel')

    fireEvent.click(toggle)
    expect(toggle.getAttribute('aria-expanded')).toBe('true')
    expect(screen.getByRole('heading', { level: 2, name: 'New walk-up order' })).toBeTruthy()

    await screen.findByText('Negroni')
    expect(screen.getByText('Margarita')).toBeTruthy()
    expect(screen.getByText('Sparkling Water')).toBeTruthy()
    expect(screen.getByRole('group', { name: 'Classics' })).toBeTruthy()
    expect(screen.getByRole('group', { name: 'Beer & Wine' })).toBeTruthy()
    expect(screen.getByRole('group', { name: 'Other' })).toBeTruthy()
    expect(screen.queryByText('House Lager')).toBeNull()

    const negroniRow = screen.getByText('Negroni').closest('li')
    expect(negroniRow?.textContent).toContain('$12.00')
    const waterRow = screen.getByText('Sparkling Water').closest('li')
    expect(waterRow?.textContent).toContain('Free')

    expect(screen.getByLabelText('Quantity for Negroni')).toBeTruthy()
    expect(screen.getByLabelText('Quantity for Margarita')).toBeTruthy()
    expect(screen.getByLabelText('Quantity for Sparkling Water')).toBeTruthy()
    expect(screen.getByLabelText('Guest name (optional)')).toBeTruthy()
    expect(screen.getByLabelText('Order note (optional)')).toBeTruthy()
    expect(screen.queryByLabelText('Note for Negroni (optional)')).toBeNull()
    expect(screen.queryByLabelText('Note for House Lager (optional)')).toBeNull()

    const submit = screen.getByRole('button', { name: 'Submit order' }) as HTMLButtonElement
    expect(submit.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Quantity for Negroni'), { target: { value: '0' } })
    expect(submit.disabled).toBe(true)
    fireEvent.change(screen.getByLabelText('Quantity for Negroni'), { target: { value: '2' } })
    expect(submit.disabled).toBe(false)
    expect(screen.getByText(/\$24\.00/)).toBeTruthy()
    expect(screen.getByLabelText('Note for Negroni (optional)')).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Quantity for Negroni'), { target: { value: '0' } })
    expect(screen.queryByLabelText('Note for Negroni (optional)')).toBeNull()

    expect(calls).toContainEqual({ url: '/api/staff/me', method: 'GET', body: undefined })
    expect(calls).toContainEqual({ url: '/api/staff/orders', method: 'GET', body: undefined })
    expect(calls).toContainEqual({ url: '/api/bars/demo-bar', method: 'GET', body: undefined })
  })

  it('shows an exact zero total for an empty walk-up draft', async () => {
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Margarita')

    const total = document.querySelector('.walkup-total')
    expect(total?.textContent).toBe('Total: $0.00')
    const submit = screen.getByRole('button', { name: 'Submit order' }) as HTMLButtonElement
    expect(submit.disabled).toBe(true)
  })

  it('reserves Free for a non-empty walk-up draft made of zero-priced drinks', async () => {
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Margarita')

    fireEvent.change(screen.getByLabelText('Quantity for Sparkling Water'), {
      target: { value: '1' },
    })
    expect(document.querySelector('.walkup-total')?.textContent).toBe('Total: Free')
    const submit = screen.getByRole('button', { name: 'Submit order' }) as HTMLButtonElement
    expect(submit.disabled).toBe(false)
  })

  it('submits the selected drinks and refreshes the queue', async () => {
    const created = createOrder()
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        const postCount = calls.filter((call) => call.method === 'POST').length
        return jsonResponse({ orders: postCount > 0 ? [created] : [] })
      }
      if (url === '/api/staff/orders' && method === 'POST') return jsonResponse(created, 201)
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Margarita')

    fireEvent.change(screen.getByLabelText('Guest name (optional)'), {
      target: { value: '  Walk-up Guest  ' },
    })
    fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
      target: { value: '2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))

    await waitFor(() => {
      const post = calls.find((call) => call.method === 'POST')
      expect(post).toBeTruthy()
      expect(post?.url).toBe('/api/staff/orders')
      expect(JSON.parse(post?.body ?? '{}')).toEqual({
        guest_name: 'Walk-up Guest',
        note: '',
        items: [{ drink_id: 'drink-margarita', quantity: 2, note: '' }],
      })
    })

    await waitFor(() => {
      expect(screen.queryByRole('heading', { level: 2, name: 'New walk-up order' })).toBeNull()
    })
    const card = (await screen.findByText('Walk-up Guest')).closest('li')
    expect(card?.textContent).toContain('2 × Margarita')
    expect(card?.textContent).toContain('$22.00')
    expect(card?.textContent).toContain('pending')
  })

  it('sends order and item notes and renders notes on the queue card', async () => {
    const created = createOrder({
      guest_name: 'Note Guest',
      note: 'Table 3',
      items: [
        {
          id: 'item-margarita',
          drink_id: 'drink-margarita',
          drink_name: 'Margarita',
          unit_price_cents: 1100,
          quantity: 2,
          note: 'No ice, extra lime',
        },
      ],
    })
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        const postCount = calls.filter((call) => call.method === 'POST').length
        return jsonResponse({ orders: postCount > 0 ? [created] : [] })
      }
      if (url === '/api/staff/orders' && method === 'POST') return jsonResponse(created, 201)
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Margarita')

    fireEvent.change(screen.getByLabelText('Guest name (optional)'), {
      target: { value: '  Note Guest  ' },
    })
    fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
      target: { value: '2' },
    })
    fireEvent.change(screen.getByLabelText('Order note (optional)'), {
      target: { value: '  Table 3  ' },
    })
    fireEvent.change(screen.getByLabelText('Note for Margarita (optional)'), {
      target: { value: '  No ice, extra lime  ' },
    })
    expect(screen.getByLabelText('Order note (optional)')).toHaveProperty('maxLength', 500)
    expect(screen.getByLabelText('Note for Margarita (optional)')).toHaveProperty('maxLength', 200)
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))

    await waitFor(() => {
      const post = calls.find((call) => call.method === 'POST')
      expect(post).toBeTruthy()
      expect(JSON.parse(post?.body ?? '{}')).toEqual({
        guest_name: 'Note Guest',
        note: 'Table 3',
        items: [{ drink_id: 'drink-margarita', quantity: 2, note: 'No ice, extra lime' }],
      })
    })

    const card = (await screen.findByText('Note Guest')).closest('li')
    expect(card?.querySelector('.queue-note')?.textContent).toBe('Note: Table 3')
    expect(card?.querySelector('.queue-item-note')?.textContent).toBe('Note: No ice, extra lime')
  })

  it('confirms and reveals a newly created walk-up order', async () => {
    const older1 = createOrder({
      id: 'order-older-1',
      guest_name: 'Alex',
      created_at: '2026-12-21T09:00:00Z',
    })
    const older2 = createOrder({
      id: 'order-older-2',
      guest_name: 'Sam',
      created_at: '2026-12-21T09:30:00Z',
    })
    const created = createOrder()
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        const postCount = calls.filter((call) => call.method === 'POST').length
        return jsonResponse({
          orders: postCount > 0 ? [older1, older2, created] : [older1, older2],
        })
      }
      if (url === '/api/staff/orders' && method === 'POST') return jsonResponse(created, 201)
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Margarita')

    fireEvent.change(screen.getByLabelText('Guest name (optional)'), {
      target: { value: '  Walk-up Guest  ' },
    })
    fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
      target: { value: '2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))

    await waitFor(() => {
      expect(screen.queryByRole('heading', { level: 2, name: 'New walk-up order' })).toBeNull()
    })
    await expectStatusText('Order added for Walk-up Guest')

    const cards = document.querySelectorAll<HTMLLIElement>('.queue-list .queue-card')
    expect(Array.from(cards).map((card) => card.querySelector('h2')?.textContent)).toEqual([
      'Alex',
      'Sam',
      'Walk-up Guest',
    ])
    const newCard = cards[2]
    expect(newCard.classList.contains('queue-card-new')).toBe(true)
    expect(newCard.getAttribute('data-new')).toBe('true')

    await waitFor(() => {
      expect(scrolled).toHaveLength(1)
      expect(scrolled[0].element).toBe(newCard)
      expect(scrolled[0].options).toEqual({ block: 'center' })
      const heading = newCard.querySelector('h2')
      expect(heading?.tabIndex).toBe(-1)
      expect(document.activeElement).toBe(heading)
    })

    fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
    expect(screen.getByRole('status').textContent).toBe('')
    expect(newCard.classList.contains('queue-card-new')).toBe(false)
    expect(newCard.getAttribute('data-new')).toBeNull()
  })

  it('confirms an unnamed walk-up order as Guest', async () => {
    const created = createOrder({ id: 'order-unnamed', guest_name: '' })
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        const postCount = calls.filter((call) => call.method === 'POST').length
        return jsonResponse({ orders: postCount > 0 ? [created] : [] })
      }
      if (url === '/api/staff/orders' && method === 'POST') return jsonResponse(created, 201)
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Margarita')
    fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
      target: { value: '1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))

    await expectStatusText('Order added for Guest')
    const card = (await screen.findByText('Guest')).closest('li')
    expect(card?.querySelector('h2')?.textContent).toBe('Guest')
  })

  it('falls back to a generic confirmation when the POST body is unreadable', async () => {
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      if (url === '/api/staff/orders' && method === 'POST') {
        return {
          ok: true,
          status: 201,
          json: async () => {
            throw new Error('Unreadable body')
          },
        }
      }
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Margarita')
    fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
      target: { value: '1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))

    await expectStatusText('Order added')
    expect(calls.some((call) => call.method === 'POST')).toBe(true)
    await waitFor(() => {
      expect(screen.queryByRole('heading', { level: 2, name: 'New walk-up order' })).toBeNull()
    })
    expect(scrolled).toHaveLength(0)
  })

  it('clears the walk-up confirmation banner when the created order is served', async () => {
    const created = createOrder()
    let current = created
    let posted = false
    installFetch((url, method, body) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({
          orders: posted && current.status !== 'served' ? [current] : [],
        })
      }
      if (url === '/api/staff/orders' && method === 'POST') {
        posted = true
        return jsonResponse(created, 201)
      }
      if (url === `/api/staff/orders/${created.id}` && method === 'PATCH') {
        const target = (JSON.parse(body ?? '{}') as { status: string }).status
        current = { ...current, status: target }
        return jsonResponse(current)
      }
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Margarita')
    fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
      target: { value: '1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))

    await expectStatusText('Order added for Walk-up Guest')
    fireEvent.click(await screen.findByRole('button', { name: 'Accept order for Walk-up Guest' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Start preparing order for Walk-up Guest' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Mark ready order for Walk-up Guest' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Mark served order for Walk-up Guest' }))

    await waitFor(() => {
      expect(screen.getByRole('status').textContent).toBe('')
    })
    expect(screen.queryByText('Walk-up Guest')).toBeNull()
  })

  it('clears the walk-up confirmation banner when the created order is cancelled', async () => {
    const created = createOrder()
    let current = created
    let posted = false
    installFetch((url, method, body) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({
          orders: posted && current.status !== 'cancelled' ? [current] : [],
        })
      }
      if (url === '/api/staff/orders' && method === 'POST') {
        posted = true
        return jsonResponse(created, 201)
      }
      if (url === `/api/staff/orders/${created.id}` && method === 'PATCH') {
        const target = (JSON.parse(body ?? '{}') as { status: string }).status
        current = { ...current, status: target }
        return jsonResponse(current)
      }
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Margarita')
    fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
      target: { value: '1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))

    await expectStatusText('Order added for Walk-up Guest')
    vi.stubGlobal('confirm', vi.fn(() => true))
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel order for Walk-up Guest' }))

    await waitFor(() => {
      expect(screen.getByRole('status').textContent).toBe('')
    })
    expect(screen.queryByText('Walk-up Guest')).toBeNull()
  })

  it('clears a generic walk-up confirmation after any order reaches a terminal status', async () => {
    const existing = createOrder({ id: 'order-existing', guest_name: 'Existing Guest' })
    let current = existing
    installFetch((url, method, body) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({
          orders: current.status === 'cancelled' ? [] : [current],
        })
      }
      if (url === '/api/staff/orders' && method === 'POST') {
        return {
          ok: true,
          status: 201,
          json: async () => {
            throw new Error('Unreadable body')
          },
        }
      }
      if (url === `/api/staff/orders/${existing.id}` && method === 'PATCH') {
        const target = (JSON.parse(body ?? '{}') as { status: string }).status
        current = { ...current, status: target }
        return jsonResponse(current)
      }
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Margarita')
    fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
      target: { value: '1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))

    await expectStatusText('Order added')
    vi.stubGlobal('confirm', vi.fn(() => true))
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel order for Existing Guest' }))

    await waitFor(() => {
      expect(screen.getByRole('status').textContent).toBe('')
    })
    expect(screen.queryByText('Existing Guest')).toBeNull()
  })

  it('clears the walk-up confirmation banner when a poll reports the created order is gone', async () => {
    vi.useFakeTimers()
    const created = createOrder()
    let orderGets = 0
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        orderGets += 1
        if (orderGets === 1) return jsonResponse({ orders: [] })
        if (orderGets === 2) return jsonResponse({ orders: [created] })
        return jsonResponse({ orders: [] })
      }
      if (url === '/api/staff/orders' && method === 'POST') return jsonResponse(created, 201)
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
      target: { value: '2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })

    expect(screen.getByRole('status').textContent).toBe('Order added for Walk-up Guest')
    expect(document.querySelector('.queue-card-new')).toBeTruthy()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000)
    })

    expect(screen.getByRole('status').textContent).toBe('')
    expect(screen.queryByText('Walk-up Guest')).toBeNull()
    expect(document.querySelector('.queue-card-new')).toBeNull()
    expect(document.querySelector('[data-new="true"]')).toBeNull()
  })

  it('keeps the walk-up confirmation banner when the post-create refresh has not seen the new order', async () => {
    vi.useFakeTimers()
    const created = createOrder()
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      if (url === '/api/staff/orders' && method === 'POST') return jsonResponse(created, 201)
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
      target: { value: '2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })

    expect(screen.getByRole('status').textContent).toBe('Order added for Walk-up Guest')

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000)
    })

    expect(screen.getByRole('status').textContent).toBe('')
  })

  it('keeps the walk-up confirmation banner when a poll still contains the created order', async () => {
    vi.useFakeTimers()
    const created = createOrder()
    let gets = 0
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        gets += 1
        return jsonResponse({ orders: gets === 1 ? [] : [created] })
      }
      if (url === '/api/staff/orders' && method === 'POST') return jsonResponse(created, 201)
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    await submitWalkUp()
    expect(screen.getByRole('status').textContent).toBe('Order added for Walk-up Guest')
    expect(document.querySelector('.queue-card-new')).toBeTruthy()

    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000)
    })

    expect(gets).toBe(3)
    expect(screen.getByRole('status').textContent).toBe('Order added for Walk-up Guest')
    expect(document.querySelector('.queue-card-new')).toBeTruthy()
    expect(document.querySelector('[data-new="true"]')).toBeTruthy()
  })

  it('keeps a newer walk-up confirmation when an older in-flight poll resolves empty', async () => {
    vi.useFakeTimers()
    const first = createOrder({ id: 'order-first' })
    const second = createOrder({ id: 'order-second' })
    let gets = 0
    let posts = 0
    let release!: () => void
    const stale = new Promise<{ orders: unknown[] }>((resolve) => {
      release = () => resolve({ orders: [] })
    })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        gets += 1
        if (gets === 1) return jsonResponse({ orders: [] })
        if (gets === 2) return jsonResponse({ orders: [first] })
        if (gets === 3) {
          return { ok: true, status: 200, json: () => stale } as ReturnType<
            typeof jsonResponse
          >
        }
        return jsonResponse({ orders: [second] })
      }
      if (url === '/api/staff/orders' && method === 'POST') {
        posts += 1
        return jsonResponse(posts === 1 ? first : second, 201)
      }
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    await submitWalkUp()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000)
    })
    expect(gets).toBe(3)

    await submitWalkUp()
    expect(gets).toBe(4)
    expect(screen.getByRole('status').textContent).toBe('Order added for Walk-up Guest')
    expect(document.querySelector('.queue-card-new')).toBeTruthy()

    await act(async () => {
      release()
      await vi.advanceTimersByTimeAsync(0)
    })

    expect(screen.getByRole('status').textContent).toBe('Order added for Walk-up Guest')
    expect(screen.getByRole('heading', { name: 'Walk-up Guest' })).toBeTruthy()
    expect(document.querySelector('.queue-card-new')).toBeTruthy()
  })

  it('does not re-reveal the new order on polling refreshes', async () => {
    vi.useFakeTimers()
    const older = createOrder({ id: 'order-older-1', guest_name: 'Alex' })
    const created = createOrder()
    let polls = 0
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        polls += 1
        const postCount = calls.filter((call) => call.method === 'POST').length
        return jsonResponse({ orders: postCount > 0 ? [older, created] : [older] })
      }
      if (url === '/api/staff/orders' && method === 'POST') return jsonResponse(created, 201)
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })
    fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
      target: { value: '2' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))
    await act(async () => {
      await vi.advanceTimersByTimeAsync(0)
    })

    expect(screen.getByRole('status').textContent).toBe('Order added for Walk-up Guest')
    expect(scrolled).toHaveLength(1)
    const headings = document.querySelectorAll<HTMLElement>('.queue-card h2')
    expect(document.activeElement).toBe(headings[1])
    headings[0].focus()
    expect(document.activeElement).toBe(headings[0])

    const pollsBefore = polls
    await act(async () => {
      await vi.advanceTimersByTimeAsync(3000)
    })
    expect(polls).toBe(pollsBefore + 1)
    expect(scrolled).toHaveLength(1)
    expect(document.activeElement).toBe(headings[0])
  })

  it('shows the server detail inline when order creation fails', async () => {
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      if (url === '/api/staff/orders' && method === 'POST') {
        return jsonResponse({ detail: 'Drink is not available' }, 409)
      }
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Negroni')

    const nameInput = screen.getByLabelText('Guest name (optional)')
    fireEvent.change(nameInput, {
      target: { value: 'Retry Guest' },
    })
    fireEvent.change(screen.getByLabelText('Quantity for Negroni'), {
      target: { value: '1' },
    })
    nameInput.focus()
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe('Drink is not available')
    expect(screen.getByRole('heading', { level: 2, name: 'New walk-up order' })).toBeTruthy()
    expect((screen.getByLabelText('Guest name (optional)') as HTMLInputElement).value).toBe(
      'Retry Guest',
    )
    expect((screen.getByLabelText('Quantity for Negroni') as HTMLInputElement).value).toBe('1')
    expect(screen.getByRole('status').textContent).toBe('')
    expect(scrolled).toHaveLength(0)
    expect(document.activeElement).toBe(nameInput)
  })

  it('switches to the signed-out state when order creation returns 401', async () => {
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      if (url === '/api/staff/orders' && method === 'POST') {
        return jsonResponse({ detail: 'Not authenticated' }, 401)
      }
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Negroni')
    fireEvent.change(screen.getByLabelText('Quantity for Negroni'), {
      target: { value: '1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))

    expect(await screen.findByRole('alert')).toBeTruthy()
    expectSignedOutGuard()
    expect(screen.queryByRole('status')).toBeNull()
    expect(scrolled).toHaveLength(0)
    expect(document.activeElement?.tagName).not.toBe('H2')
  })

  it('retries loading the walk-up menu after a 500 error', async () => {
    let menuCalls = 0
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      if (url === '/api/bars/demo-bar') {
        menuCalls += 1
        if (menuCalls === 1) return jsonResponse({ detail: 'Server error' }, 500)
        return jsonResponse(menuPayload)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    expect(await screen.findByRole('alert')).toHaveProperty('textContent', 'Could not load menu')
    expect(screen.getByRole('heading', { level: 2, name: 'New walk-up order' })).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Negroni')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Submit order' })).toBeTruthy()
    expect(menuCalls).toBe(2)
  })

  it('retries loading the walk-up menu after a network error', async () => {
    let menuCalls = 0
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      if (url === '/api/bars/demo-bar') {
        menuCalls += 1
        if (menuCalls === 1) throw new Error('network down')
        return jsonResponse(menuPayload)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    expect(await screen.findByRole('alert')).toHaveProperty('textContent', 'Could not load menu')
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(await screen.findByText('Margarita')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Submit order' })).toBeTruthy()
    expect(menuCalls).toBe(2)
  })
})

describe('StaffQueuePage money modes', () => {
  const yenMe = {
    ...mePayload,
    bar: {
      ...mePayload.bar,
      currency: 'JPY',
      price_exponent_mode: 'minor_units',
    },
  }
  const yenMenu = {
    ...menuPayload,
    bar: {
      ...menuPayload.bar,
      currency: 'JPY',
      price_exponent_mode: 'minor_units',
    },
    drinks: [
      {
        id: 'drink-sake',
        category_id: 'cat-classics',
        name: 'Sake',
        description: '',
        price_cents: 500,
        image_url: null,
        is_available: true,
        sort_order: 0,
      },
    ],
  }

  it('renders queue totals with each order snapshot instead of the current bar mode', async () => {
    const yenOrder = createOrder({
      id: 'order-yen',
      guest_name: 'Yen Guest',
      currency: 'JPY',
      price_exponent_mode: 'minor_units',
      total_cents: 500,
      items: [
        {
          id: 'item-yen',
          drink_id: 'drink-sake',
          drink_name: 'Sake',
          unit_price_cents: 500,
          quantity: 1,
          note: '',
        },
      ],
    })
    const legacyOrder = createOrder({
      id: 'order-legacy',
      guest_name: 'Legacy Guest',
      currency: 'USD',
      price_exponent_mode: 'legacy_100',
      total_cents: 1200,
    })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(yenMe)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [yenOrder, legacyOrder] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const yenCard = (await screen.findByText('Yen Guest')).closest('li')
    expect(yenCard?.textContent).toContain('¥500')
    const legacyCard = screen.getByText('Legacy Guest').closest('li')
    expect(legacyCard?.textContent).toContain('$12.00')
  })

  it('treats NULL or missing order snapshot mode as legacy_100 in the queue', async () => {
    const nullModeOrder = createOrder({
      id: 'order-null-mode',
      guest_name: 'Null Mode Guest',
      currency: 'JPY',
      price_exponent_mode: null,
      total_cents: 500,
    })
    const missingModeOrder = createOrder({
      id: 'order-missing-mode',
      guest_name: 'Missing Mode Guest',
      currency: 'JPY',
      total_cents: 500,
    })
    delete (missingModeOrder as { price_exponent_mode?: unknown }).price_exponent_mode
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(yenMe)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [nullModeOrder, missingModeOrder] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const nullCard = (await screen.findByText('Null Mode Guest')).closest('li')
    expect(nullCard?.textContent).toContain('¥5')
    expect(nullCard?.textContent).not.toContain('¥500')
    const missingCard = screen.getByText('Missing Mode Guest').closest('li')
    expect(missingCard?.textContent).toContain('¥5')
    expect(missingCard?.textContent).not.toContain('¥500')
  })

  it('renders minor_units JPY prices and totals in the walk-up order form', async () => {
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(yenMe)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      if (url === '/api/bars/demo-bar') return jsonResponse(yenMenu)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Sake')
    expect(screen.getByText('Sake').closest('li')?.textContent).toContain('¥500')
    expect(document.querySelector('.walkup-total')?.textContent).toBe('Total: ¥0')
    fireEvent.change(screen.getByLabelText('Quantity for Sake'), { target: { value: '2' } })
    expect(document.querySelector('.walkup-total')?.textContent).toBe('Total: ¥1,000')
  })
})

describe('StaffQueuePage payment fields and checkout link', () => {
  it('renders payment status/state and creates a walk-up checkout link with QR', async () => {
    const me = {
      ...mePayload,
      bar: { ...mePayload.bar, currency: 'JPY', payments_enabled: true },
    }
    const unpaidOrder = createOrder({
      id: 'order-unpaid',
      guest_name: 'Walk-up Pay Guest',
      payment_status: 'unpaid',
      total_cents: 1500,
      currency: 'JPY',
      price_exponent_mode: 'minor_units',
      table_label: '4',
      payment_state: null,
      checkout_url: null,
    })
    const processingOrder = createOrder({
      id: 'order-processing',
      guest_name: 'Processing Guest',
      payment_status: 'unpaid',
      total_cents: 900,
      payment_state: 'processing',
    })
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(me)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [unpaidOrder, processingOrder] })
      }
      if (url === '/api/staff/orders/order-unpaid/checkout-session' && method === 'POST') {
        return jsonResponse({
          payment_session_id: 'session-1',
          provider: 'stub',
          checkout_url: 'https://checkout.example/session-1',
          expires_at: '2099-01-01T00:00:00Z',
          amount_cents: 1500,
          currency: 'JPY',
        })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const card = (await screen.findByText('Walk-up Pay Guest')).closest('li')
    expect(card?.textContent).toContain('Payment: Unpaid')
    expect(card?.textContent).toContain('Table 4')
    expect(card?.querySelector('.queue-total')?.textContent).toContain('¥1,500')
    const processingCard = screen.getByText('Processing Guest').closest('li')
    expect(processingCard?.textContent).toContain('Payment state: Processing')
    expect(
      within(processingCard as HTMLElement).queryByRole('button', {
        name: 'Create checkout link',
      }),
    ).toBeNull()

    fireEvent.click(
      within(card as HTMLElement).getByRole('button', { name: 'Create checkout link' }),
    )
    const link = await within(card as HTMLElement).findByRole('link', {
      name: 'Open checkout link',
    })
    expect(link.getAttribute('href')).toBe('https://checkout.example/session-1')
    expect(
      within(card as HTMLElement).getByRole('img', { name: 'Checkout link QR code' }),
    ).toBeTruthy()
    expect(card?.textContent).toContain('Payment state: Open')
    expect(
      within(card as HTMLElement).queryByRole('button', { name: 'Create checkout link' }),
    ).toBeNull()
    expect(
      calls.some(
        (call) =>
          call.method === 'POST' &&
          call.url === '/api/staff/orders/order-unpaid/checkout-session',
      ),
    ).toBe(true)
  })

  it('explains when a checkout link is still being created', async () => {
    const me = {
      ...mePayload,
      bar: { ...mePayload.bar, payments_enabled: true },
    }
    const unpaidOrder = createOrder({
      id: 'order-unpaid',
      guest_name: 'Creating Guest',
      payment_status: 'unpaid',
      payment_state: 'creating',
    })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(me)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [unpaidOrder] })
      }
      if (url === '/api/staff/orders/order-unpaid/checkout-session' && method === 'POST') {
        return jsonResponse({ detail: 'Checkout session is being created' }, 202)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const card = (await screen.findByText('Creating Guest')).closest('li')
    fireEvent.click(
      within(card as HTMLElement).getByRole('button', { name: 'Create checkout link' }),
    )
    expect(await screen.findByRole('alert')).toHaveProperty(
      'textContent',
      'Checkout session is being created',
    )
  })
})

describe('StaffQueuePage table view and session close', () => {
  const tablePayload: Array<{
    id: string
    label: string
    is_active: boolean
    session_epoch: number
    session_closed_at: string | null
    active_order_count: number
  }> = [
    {
      id: 'table-1',
      label: '4',
      is_active: true,
      session_epoch: 0,
      session_closed_at: null,
      active_order_count: 1,
    },
    {
      id: 'table-2',
      label: 'Patio 5',
      is_active: true,
      session_epoch: 0,
      session_closed_at: null,
      active_order_count: 0,
    },
  ]

  it('shows table labels prominently and filters by table and walk-up orders', async () => {
    const tableOrder = createOrder({
      id: 'order-table',
      guest_name: 'Table Guest',
      table_id: 'table-1',
      table_label: '4',
    })
    const walkupOrder = createOrder({
      id: 'order-walkup',
      guest_name: 'Bar Guest',
      table_id: null,
      table_label: null,
    })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [tableOrder, walkupOrder] })
      }
      if (url === '/api/staff/tables' && method === 'GET') {
        return jsonResponse({ tables: tablePayload })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const tableCard = (await screen.findByText('Table Guest')).closest('li')
    expect(
      tableCard?.querySelector('.queue-card-header .queue-table')?.textContent,
    ).toBe('Table 4')
    const walkupCard = screen.getByText('Bar Guest').closest('li')
    expect(walkupCard?.querySelector('.queue-table')).toBeNull()

    const filter = await screen.findByLabelText('Filter by table')
    fireEvent.change(filter, { target: { value: 'table-1' } })
    expect(screen.getByText('Table Guest')).toBeTruthy()
    expect(screen.queryByText('Bar Guest')).toBeNull()

    fireEvent.change(filter, { target: { value: 'unassigned' } })
    expect(screen.getByText('Bar Guest')).toBeTruthy()
    expect(screen.queryByText('Table Guest')).toBeNull()

    fireEvent.change(filter, { target: { value: 'table-2' } })
    expect(screen.getByText('No active orders for this filter')).toBeTruthy()

    fireEvent.change(filter, { target: { value: 'all' } })
    expect(screen.getByText('Table Guest')).toBeTruthy()
    expect(screen.getByText('Bar Guest')).toBeTruthy()
  })

  it('labels table status and disables Close session for inactive tables', async () => {
    const confirm = vi.fn(() => true)
    vi.stubGlobal('confirm', confirm)
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') return jsonResponse({ orders: [] })
      if (url === '/api/staff/tables' && method === 'GET') {
        return jsonResponse({
          tables: [
            {
              id: 'table-4',
              label: '4',
              is_active: true,
              session_epoch: 0,
              session_closed_at: null,
              active_order_count: 0,
            },
            {
              id: 'table-12',
              label: '12',
              is_active: false,
              session_epoch: 0,
              session_closed_at: null,
              active_order_count: 0,
            },
          ],
        })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const sessions = await screen.findByRole('region', { name: 'Table sessions' })

    const inactiveRow = within(sessions).getByText('Table 12').closest('li') as HTMLElement
    expect(inactiveRow.querySelector('.table-session-status')?.textContent).toBe('Inactive')
    expect(inactiveRow.querySelector('.table-session-status')?.className).toContain('is-inactive')
    const close12 = within(inactiveRow).getByRole('button', {
      name: 'Close table 12 session',
    }) as HTMLButtonElement
    expect(close12.disabled).toBe(true)
    fireEvent.click(close12)
    expect(confirm).not.toHaveBeenCalled()
    expect(calls.some((call) => call.method === 'POST')).toBe(false)
    const inactiveMeta = inactiveRow.querySelector('.table-session-meta')?.textContent ?? ''
    expect(inactiveMeta).toBe('No active orders')
    expect(inactiveMeta).not.toContain('Inactive ·')

    const activeRow = within(sessions).getByText('Table 4').closest('li') as HTMLElement
    expect(activeRow.querySelector('.table-session-status')?.textContent).toBe('Active')
    expect(activeRow.querySelector('.table-session-status')?.className).toContain('is-active')
    const close4 = within(activeRow).getByRole('button', {
      name: 'Close table 4 session',
    }) as HTMLButtonElement
    expect(close4.disabled).toBe(false)
  })

  it('closes a table session after confirmation and shows the reset visit', async () => {
    let tables = tablePayload
    const confirm = vi.fn(() => true)
    vi.stubGlobal('confirm', confirm)
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [] })
      }
      if (url === '/api/staff/tables' && method === 'GET') {
        return jsonResponse({ tables })
      }
      if (url === '/api/staff/tables/table-1/close' && method === 'POST') {
        tables = [
          {
            ...tablePayload[0],
            session_epoch: 1,
            session_closed_at: '2026-12-29T00:00:00Z',
            active_order_count: 0,
          },
          tablePayload[1],
        ]
        return jsonResponse({ table: tables[0] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Close table 4 session' }))

    expect(confirm).toHaveBeenCalledWith(
      'Close table 4 session? Guests will start a new visit.',
    )
    await expectStatusText('Table 4 session closed — next visit starts fresh')
    expect(
      calls.some(
        (call) =>
          call.method === 'POST' && call.url === '/api/staff/tables/table-1/close',
      ),
    ).toBe(true)
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Close table 4 session' })).toBeTruthy()
    })
  })

  it('does not close a table session when confirmation is dismissed', async () => {
    const confirm = vi.fn(() => false)
    vi.stubGlobal('confirm', confirm)
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [] })
      }
      if (url === '/api/staff/tables' && method === 'GET') {
        return jsonResponse({ tables: tablePayload })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Close table 4 session' }))
    expect(confirm).toHaveBeenCalledTimes(1)
    expect(calls.some((call) => call.method === 'POST')).toBe(false)
    expect(screen.getByRole('status').textContent).toBe('')
  })

  it('shows the active-order guard detail when closing is rejected', async () => {
    const tableOrder = createOrder({
      id: 'order-active',
      guest_name: 'Active Table Guest',
      table_id: 'table-1',
      table_label: '4',
    })
    const confirm = vi.fn(() => true)
    vi.stubGlobal('confirm', confirm)
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [tableOrder] })
      }
      if (url === '/api/staff/tables' && method === 'GET') {
        return jsonResponse({ tables: tablePayload })
      }
      if (url === '/api/staff/tables/table-1/close' && method === 'POST') {
        return jsonResponse({ detail: 'Table has active orders' }, 409)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Close table 4 session' }))
    expect(await screen.findByRole('alert')).toHaveProperty(
      'textContent',
      'Table has active orders',
    )
    expect(screen.getByRole('status').textContent).toBe('')
    expect(screen.getByText('Active Table Guest')).toBeTruthy()
  })

  it('refreshes table sessions during polling and uses the server active count', async () => {
    vi.useFakeTimers()
    try {
      let tableGets = 0
      installFetch((url, method) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          return jsonResponse({ orders: [] })
        }
        if (url === '/api/staff/tables' && method === 'GET') {
          tableGets += 1
          if (tableGets === 1) {
            return jsonResponse({
              tables: [
                {
                  id: 'table-1',
                  label: '4',
                  is_active: true,
                  session_epoch: 0,
                  session_closed_at: null,
                  active_order_count: 2,
                },
              ],
            })
          }
          return jsonResponse({
            tables: [
              {
                id: 'table-1',
                label: '4',
                is_active: false,
                session_epoch: 1,
                session_closed_at: '2026-12-29T00:05:00Z',
                active_order_count: 0,
              },
            ],
          })
        }
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByText(/2 active orders/)).toBeTruthy()
      expect(screen.queryByText(/Inactive/)).toBeNull()

      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(screen.getByText(/Inactive/)).toBeTruthy()
      expect(document.querySelector('.table-session-meta')?.textContent).toContain(
        'No active orders',
      )
      expect(screen.getByText(/Last closed/)).toBeTruthy()
    } finally {
      vi.useRealTimers()
    }
  })

  it('refreshes table sessions and clears the error on a session-changed 409', async () => {
    const confirm = vi.fn(() => true)
    vi.stubGlobal('confirm', confirm)
    let tables = tablePayload
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [] })
      }
      if (url === '/api/staff/tables' && method === 'GET') {
        return jsonResponse({ tables })
      }
      if (url === '/api/staff/tables/table-1/close' && method === 'POST') {
        tables = [
          {
            ...tablePayload[0],
            session_epoch: 1,
            session_closed_at: '2026-12-29T00:05:00Z',
            active_order_count: 0,
          },
          tablePayload[1],
        ]
        return jsonResponse(
          { detail: 'Table session changed — refresh and retry' },
          409,
        )
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'Close table 4 session' }))
    expect(await screen.findByText(/Last closed/)).toBeTruthy()
    expect(screen.queryByRole('alert')).toBeNull()
    const tableGets = calls.filter(
      (call) => call.method === 'GET' && call.url === '/api/staff/tables',
    ).length
    expect(tableGets).toBeGreaterThanOrEqual(2)
  })

  it('keeps the surfaced order 409 detail after the recovery refresh until the next action', async () => {
    vi.useFakeTimers()
    try {
      const order = createOrder({ id: 'order-1', guest_name: 'Alex' })
      let gets = 0
      let patches = 0
      let releaseRecovery!: (response: ReturnType<typeof jsonResponse>) => void
      const recovery = new Promise<ReturnType<typeof jsonResponse>>((resolve) => {
        releaseRecovery = resolve
      })
      installFetch((url, method, body) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          gets += 1
          if (gets === 1) return jsonResponse({ orders: [order] })
          if (gets === 2) return recovery
          return jsonResponse({ orders: [{ ...order, status: 'accepted' }] })
        }
        if (url === '/api/staff/orders/order-1' && method === 'PATCH') {
          patches += 1
          if (patches === 1) return jsonResponse({ detail: 'Order changed' }, 409)
          const target = (JSON.parse(body ?? '{}') as { status: string }).status
          return jsonResponse({ ...order, status: target })
        }
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.click(screen.getByRole('button', { name: 'Accept order for Alex' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('alert').textContent).toBe('Order changed')

      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(gets).toBe(3)

      await act(async () => {
        releaseRecovery(jsonResponse({ orders: [order] }))
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('alert').textContent).toBe('Order changed')

      fireEvent.click(
        screen.getByRole('button', { name: 'Start preparing order for Alex' }),
      )
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.queryByRole('alert')).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it('clears the active-order guard error once polling shows the table empty', async () => {
    vi.useFakeTimers()
    try {
      const confirm = vi.fn(() => true)
      vi.stubGlobal('confirm', confirm)
      let tableGets = 0
      installFetch((url, method) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          return jsonResponse({ orders: [] })
        }
        if (url === '/api/staff/tables' && method === 'GET') {
          tableGets += 1
          return jsonResponse({
            tables: [
              {
                ...tablePayload[0],
                active_order_count: tableGets <= 2 ? 1 : 0,
              },
              tablePayload[1],
            ],
          })
        }
        if (url === '/api/staff/tables/table-1/close' && method === 'POST') {
          return jsonResponse({ detail: 'Table has active orders' }, 409)
        }
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.click(screen.getByRole('button', { name: 'Close table 4 session' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('alert').textContent).toBe('Table has active orders')

      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(screen.queryByRole('alert')).toBeNull()
      expect(document.querySelector('.table-session-meta')?.textContent).toContain(
        'No active orders',
      )
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('StaffQueuePage new-order alert', () => {
  afterEach(() => {
    vi.useRealTimers()
  })

  it('alerts for newly polled orders only, shows a title indicator, and clears on dismiss', async () => {
    vi.useFakeTimers()
    try {
      const existing = createOrder({
        id: 'order-existing',
        guest_name: 'Existing Guest',
        created_at: '2026-12-21T09:00:00Z',
      })
      const fresh = createOrder({
        id: 'order-fresh',
        guest_name: 'Fresh Guest',
        created_at: '2026-12-21T10:00:00Z',
      })
      let gets = 0
      installFetch((url, method) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          gets += 1
          return jsonResponse({ orders: gets === 1 ? [existing] : [existing, fresh] })
        }
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByText('Existing Guest')).toBeTruthy()
      const liveRegion = screen.getByRole('status')
      expect(liveRegion.textContent).toBe('')
      expect(document.title).toBe('Order queue — Opentap')

      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(gets).toBe(2)
      expect(screen.getByRole('status')).toBe(liveRegion)
      expect(liveRegion.textContent).toContain('New order received: Fresh Guest')
      expect(within(liveRegion).queryByRole('button')).toBeNull()
      expect(document.title).toBe('1 new order — Order queue — Opentap')
      expect(screen.getByText('Fresh Guest')).toBeTruthy()

      fireEvent.click(screen.getByRole('button', { name: 'Dismiss new order alert' }))
      expect(screen.getByRole('status')).toBe(liveRegion)
      expect(liveRegion.textContent).toBe('')
      expect(document.title).toBe('Order queue — Opentap')

      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(gets).toBe(3)
      expect(screen.getByRole('status').textContent).toBe('')
      expect(document.title).toBe('Order queue — Opentap')
    } finally {
      vi.useRealTimers()
    }
  })

  it('does not alert for orders present on the initial queue load', async () => {
    const order = createOrder({ id: 'order-initial', guest_name: 'Initial Guest' })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [order] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    expect(await screen.findByText('Initial Guest')).toBeTruthy()
    expect(screen.getByRole('status').textContent).toBe('')
    await waitFor(() => expect(document.title).toBe('Order queue — Opentap'))
  })

  it('alerts for a concurrent guest order when a walk-up order is created', async () => {
    const local = createOrder({ id: 'order-local', guest_name: 'Walk-up Guest' })
    const concurrent = createOrder({
      id: 'order-concurrent',
      guest_name: 'Concurrent Guest',
    })
    let posted = false
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: posted ? [local, concurrent] : [] })
      }
      if (url === '/api/staff/orders' && method === 'POST') {
        posted = true
        return jsonResponse(local, 201)
      }
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Margarita')
    fireEvent.change(screen.getByLabelText('Guest name (optional)'), {
      target: { value: 'Walk-up Guest' },
    })
    fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
      target: { value: '1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))

    await waitFor(() => {
      expect(screen.getByRole('status').textContent).toBe(
        'Order added for Walk-up Guest New order received: Concurrent Guest',
      )
    })
    expect(document.title).toBe('1 new order — Order queue — Opentap')
  })

  it('clears a new-order alert when the new order is acted on', async () => {
    vi.useFakeTimers()
    try {
      const fresh = createOrder({ id: 'order-fresh', guest_name: 'Fresh Guest' })
      let current = fresh
      let gets = 0
      installFetch((url, method, body) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          gets += 1
          return jsonResponse({ orders: gets === 1 ? [] : [current] })
        }
        if (url === `/api/staff/orders/${fresh.id}` && method === 'PATCH') {
          const target = (JSON.parse(body ?? '{}') as { status: string }).status
          current = { ...current, status: target }
          return jsonResponse(current)
        }
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.queryByText('Fresh Guest')).toBeNull()

      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(screen.getByRole('status').textContent).toContain(
        'New order received: Fresh Guest',
      )

      fireEvent.click(screen.getByRole('button', { name: 'Accept order for Fresh Guest' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('status').textContent).toBe('')
      expect(document.title).toBe('Order queue — Opentap')
    } finally {
      vi.useRealTimers()
    }
  })

  it('clears a new-order alert when another device acts on the order', async () => {
    vi.useFakeTimers()
    try {
      const fresh = createOrder({ id: 'order-fresh', guest_name: 'Fresh Guest' })
      let gets = 0
      installFetch((url, method) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          gets += 1
          if (gets === 1) return jsonResponse({ orders: [] })
          if (gets === 2) return jsonResponse({ orders: [fresh] })
          return jsonResponse({ orders: [{ ...fresh, status: 'accepted' }] })
        }
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(screen.getByRole('status').textContent).toContain(
        'New order received: Fresh Guest',
      )
      expect(document.title).toBe('1 new order — Order queue — Opentap')

      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(gets).toBe(3)
      expect(screen.getByRole('status').textContent).toBe('')
      expect(document.title).toBe('Order queue — Opentap')
      expect(screen.getByText('Fresh Guest')).toBeTruthy()
    } finally {
      vi.useRealTimers()
    }
  })

  it('does not alert for an unreadable walk-up response but still alerts concurrent orders', async () => {
    const local = createOrder({
      id: 'order-local',
      guest_name: 'Walk-up Guest',
      total_cents: 1100,
      items: [
        {
          id: 'item-margarita',
          drink_id: 'drink-margarita',
          drink_name: 'Margarita',
          unit_price_cents: 1100,
          quantity: 1,
          note: '',
        },
      ],
    })
    const concurrent = createOrder({
      id: 'order-concurrent',
      guest_name: 'Concurrent Guest',
    })
    let posted = false
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: posted ? [local, concurrent] : [] })
      }
      if (url === '/api/staff/orders' && method === 'POST') {
        posted = true
        return {
          ok: true,
          status: 201,
          json: async () => {
            throw new Error('Unreadable body')
          },
        }
      }
      if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(await screen.findByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Margarita')
    fireEvent.change(screen.getByLabelText('Guest name (optional)'), {
      target: { value: 'Walk-up Guest' },
    })
    fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
      target: { value: '1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))

    await waitFor(() => {
      expect(screen.getByRole('status').textContent).toBe(
        'Order added New order received: Concurrent Guest',
      )
    })
    expect(document.title).toBe('1 new order — Order queue — Opentap')
  })

  it('does not alert when a poll sees an in-flight walk-up order before the POST resolves', async () => {
    vi.useFakeTimers()
    try {
      const local = createOrder({
        id: 'order-local',
        guest_name: 'Walk-up Guest',
        total_cents: 1100,
        items: [
          {
            id: 'item-margarita',
            drink_id: 'drink-margarita',
            drink_name: 'Margarita',
            unit_price_cents: 1100,
            quantity: 1,
            note: '',
          },
        ],
      })
      let posted = false
      let releasePost!: (response: ReturnType<typeof jsonResponse>) => void
      const pendingPost = new Promise<ReturnType<typeof jsonResponse>>((resolve) => {
        releasePost = resolve
      })
      installFetch((url, method) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          return jsonResponse({ orders: posted ? [local] : [] })
        }
        if (url === '/api/staff/orders' && method === 'POST') {
          posted = true
          return pendingPost
        }
        if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByText('Margarita')).toBeTruthy()
      fireEvent.change(screen.getByLabelText('Guest name (optional)'), {
        target: { value: 'Walk-up Guest' },
      })
      fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
        target: { value: '1' },
      })
      fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(
        (screen.getByRole('button', { name: 'New walk-up order' }) as HTMLButtonElement)
          .disabled,
      ).toBe(true)

      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(screen.getByText('Walk-up Guest')).toBeTruthy()
      expect(screen.getByRole('status').textContent).toBe('')
      expect(document.title).toBe('Order queue — Opentap')

      await act(async () => {
        releasePost(jsonResponse(local, 201))
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('status').textContent).toBe(
        'Order added for Walk-up Guest',
      )
      expect(document.title).toBe('Order queue — Opentap')
      expect(
        (screen.getByRole('button', { name: 'New walk-up order' }) as HTMLButtonElement)
          .disabled,
      ).toBe(false)
    } finally {
      vi.useRealTimers()
    }
  })

  it('does not leave a stale draft after an unreadable walk-up response poll race', async () => {
    vi.useFakeTimers()
    try {
      const local = createOrder({
        id: 'order-local',
        guest_name: 'Walk-up Guest',
        total_cents: 1100,
        items: [
          {
            id: 'item-margarita',
            drink_id: 'drink-margarita',
            drink_name: 'Margarita',
            unit_price_cents: 1100,
            quantity: 1,
            note: '',
          },
        ],
      })
      const later = { ...local, id: 'order-later' }
      let posted = false
      let includeLater = false
      let releasePost!: (response: ReturnType<typeof jsonResponse>) => void
      const pendingPost = new Promise<ReturnType<typeof jsonResponse>>((resolve) => {
        releasePost = resolve
      })
      installFetch((url, method) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          if (!posted) return jsonResponse({ orders: [] })
          return jsonResponse({ orders: includeLater ? [local, later] : [local] })
        }
        if (url === '/api/staff/orders' && method === 'POST') {
          posted = true
          return pendingPost
        }
        if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.change(screen.getByLabelText('Guest name (optional)'), {
        target: { value: 'Walk-up Guest' },
      })
      fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
        target: { value: '1' },
      })
      fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(screen.getByRole('status').textContent).toBe('')
      expect(document.title).toBe('Order queue — Opentap')

      await act(async () => {
        releasePost({
          ok: true,
          status: 201,
          json: async () => {
            throw new Error('Unreadable body')
          },
        })
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('status').textContent).toBe('Order added')
      expect(document.title).toBe('Order queue — Opentap')

      includeLater = true
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(screen.getByRole('status').textContent).toContain(
        'New order received: Walk-up Guest',
      )
      expect(document.title).toBe('1 new order — Order queue — Opentap')
    } finally {
      vi.useRealTimers()
    }
  })

  it('reconciles an identical concurrent order by the returned walk-up id', async () => {
    vi.useFakeTimers()
    try {
      const local = createOrder({
        id: 'order-local',
        guest_name: 'Walk-up Guest',
        total_cents: 1100,
        items: [
          {
            id: 'item-margarita',
            drink_id: 'drink-margarita',
            drink_name: 'Margarita',
            unit_price_cents: 1100,
            quantity: 1,
            note: '',
          },
        ],
      })
      const concurrent = { ...local, id: 'order-concurrent' }
      let posted = false
      let releasePost!: (response: ReturnType<typeof jsonResponse>) => void
      const pendingPost = new Promise<ReturnType<typeof jsonResponse>>((resolve) => {
        releasePost = resolve
      })
      installFetch((url, method) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          return jsonResponse({ orders: posted ? [concurrent, local] : [] })
        }
        if (url === '/api/staff/orders' && method === 'POST') {
          posted = true
          return pendingPost
        }
        if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.change(screen.getByLabelText('Guest name (optional)'), {
        target: { value: 'Walk-up Guest' },
      })
      fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
        target: { value: '1' },
      })
      fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(screen.getByRole('status').textContent).toBe('')
      expect(document.title).toBe('Order queue — Opentap')

      await act(async () => {
        releasePost(jsonResponse(local, 201))
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('status').textContent).toContain(
        'New order received: Walk-up Guest',
      )
      expect(document.title).toBe('1 new order — Order queue — Opentap')
    } finally {
      vi.useRealTimers()
    }
  })

  it('releases a content-matched order as new when the walk-up POST fails', async () => {
    vi.useFakeTimers()
    try {
      const concurrent = createOrder({
        id: 'order-concurrent',
        guest_name: 'Walk-up Guest',
        total_cents: 1100,
        items: [
          {
            id: 'item-margarita',
            drink_id: 'drink-margarita',
            drink_name: 'Margarita',
            unit_price_cents: 1100,
            quantity: 1,
            note: '',
          },
        ],
      })
      let posted = false
      let releasePost!: (response: ReturnType<typeof jsonResponse>) => void
      const pendingPost = new Promise<ReturnType<typeof jsonResponse>>((resolve) => {
        releasePost = resolve
      })
      installFetch((url, method) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          return jsonResponse({ orders: posted ? [concurrent] : [] })
        }
        if (url === '/api/staff/orders' && method === 'POST') {
          posted = true
          return pendingPost
        }
        if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.change(screen.getByLabelText('Guest name (optional)'), {
        target: { value: 'Walk-up Guest' },
      })
      fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
        target: { value: '1' },
      })
      fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(screen.getByRole('status').textContent).toBe('')

      await act(async () => {
        releasePost(jsonResponse({ detail: 'Could not create order' }, 500))
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('status').textContent).toContain(
        'New order received: Walk-up Guest',
      )
      expect(document.title).toBe('1 new order — Order queue — Opentap')
    } finally {
      vi.useRealTimers()
    }
  })

  it('alerts for multiple simultaneous new orders and counts the remaining alert', async () => {
    vi.useFakeTimers()
    try {
      const first = createOrder({
        id: 'order-first',
        guest_name: 'First Guest',
        created_at: '2026-12-21T10:00:00Z',
      })
      const second = createOrder({
        id: 'order-second',
        guest_name: 'Second Guest',
        created_at: '2026-12-21T10:01:00Z',
      })
      let fetched = 0
      let current = [first, second]
      installFetch((url, method, body) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          fetched += 1
          return jsonResponse({ orders: fetched === 1 ? [] : current })
        }
        if (url === '/api/staff/orders/order-first' && method === 'PATCH') {
          const target = (JSON.parse(body ?? '{}') as { status: string }).status
          current = [{ ...first, status: target }, second]
          return jsonResponse(current[0])
        }
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(screen.getByRole('status').textContent).toBe(
        '2 new orders received: First Guest, Second Guest',
      )
      expect(document.title).toBe('2 new orders — Order queue — Opentap')

      fireEvent.click(screen.getByRole('button', { name: 'Accept order for First Guest' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('status').textContent).toBe(
        'New order received: Second Guest',
      )
      expect(document.title).toBe('1 new order — Order queue — Opentap')
    } finally {
      vi.useRealTimers()
    }
  })

  it('expires an unreadable walk-up draft when the local order is already accepted', async () => {
    vi.useFakeTimers()
    try {
      const local = createOrder({
        id: 'order-local',
        guest_name: 'Walk-up Guest',
        status: 'accepted',
        total_cents: 1100,
        items: [
          {
            id: 'item-margarita',
            drink_id: 'drink-margarita',
            drink_name: 'Margarita',
            unit_price_cents: 1100,
            quantity: 1,
            note: '',
          },
        ],
      })
      const later = { ...local, id: 'order-later', status: 'pending' }
      let posted = false
      let includeLater = false
      installFetch((url, method) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          if (!posted) return jsonResponse({ orders: [] })
          return jsonResponse({ orders: includeLater ? [local, later] : [local] })
        }
        if (url === '/api/staff/orders' && method === 'POST') {
          posted = true
          return {
            ok: true,
            status: 201,
            json: async () => {
              throw new Error('Unreadable body')
            },
          }
        }
        if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.change(screen.getByLabelText('Guest name (optional)'), {
        target: { value: 'Walk-up Guest' },
      })
      fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
        target: { value: '1' },
      })
      fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('status').textContent).toBe('Order added')
      expect(document.title).toBe('Order queue — Opentap')

      includeLater = true
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(screen.getByRole('status').textContent).toContain(
        'New order received: Walk-up Guest',
      )
      expect(document.title).toBe('1 new order — Order queue — Opentap')
    } finally {
      vi.useRealTimers()
    }
  })

  it('suppresses a local walk-up created before an identical concurrent order on unreadable POST', async () => {
    vi.useFakeTimers()
    try {
      vi.setSystemTime(new Date('2026-12-21T10:00:00.750Z'))
      const local = createOrder({
        id: 'order-local',
        guest_name: 'Walk-up Guest',
        created_at: '2026-12-21T10:00:00Z',
        total_cents: 1100,
        items: [
          {
            id: 'item-margarita',
            drink_id: 'drink-margarita',
            drink_name: 'Margarita',
            unit_price_cents: 1100,
            quantity: 1,
            note: '',
          },
        ],
      })
      const concurrent = {
        ...local,
        id: 'order-concurrent',
        created_at: '2026-12-21T10:00:01Z',
      }
      let posted = false
      let current = [local, concurrent]
      let releasePost!: (response: ReturnType<typeof jsonResponse>) => void
      const pendingPost = new Promise<ReturnType<typeof jsonResponse>>((resolve) => {
        releasePost = resolve
      })
      installFetch((url, method, body) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          return jsonResponse({ orders: posted ? current : [] })
        }
        if (url === '/api/staff/orders' && method === 'POST') {
          posted = true
          return pendingPost
        }
        if (url === '/api/staff/orders/order-concurrent' && method === 'PATCH') {
          const target = (JSON.parse(body ?? '{}') as { status: string }).status
          const updated = { ...concurrent, status: target }
          current = [local, updated]
          return jsonResponse(updated)
        }
        if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      const { container } = renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.change(screen.getByLabelText('Guest name (optional)'), {
        target: { value: 'Walk-up Guest' },
      })
      fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
        target: { value: '1' },
      })
      fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(screen.getByRole('status').textContent).toBe('')

      await act(async () => {
        releasePost({
          ok: true,
          status: 201,
          json: async () => {
            throw new Error('Unreadable body')
          },
        })
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('status').textContent).toContain(
        'New order received: Walk-up Guest',
      )
      expect(document.title).toBe('1 new order — Order queue — Opentap')

      const concurrentCard = Array.from(
        container.querySelectorAll('.queue-card'),
      ).find(
        (card) =>
          card.querySelector('time')?.getAttribute('dateTime') ===
          concurrent.created_at,
      ) as HTMLElement | undefined
      expect(concurrentCard).toBeTruthy()
      fireEvent.click(
        within(concurrentCard as HTMLElement).getByRole('button', {
          name: /^Accept order for/,
        }),
      )
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('status').textContent).not.toContain('New order')
      expect(document.title).toBe('Order queue — Opentap')
    } finally {
      vi.useRealTimers()
    }
  })

  it('does not resurrect a dismissed alert when an in-flight refresh resolves with the order', async () => {
    vi.useFakeTimers()
    try {
      const fresh = createOrder({ id: 'order-fresh', guest_name: 'Fresh Guest' })
      let gets = 0
      let releaseStale!: (response: ReturnType<typeof jsonResponse>) => void
      installFetch((url, method) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          gets += 1
          if (gets === 1) return jsonResponse({ orders: [] })
          if (gets === 2) return jsonResponse({ orders: [fresh] })
          if (gets === 3) {
            return new Promise<ReturnType<typeof jsonResponse>>((resolve) => {
              releaseStale = resolve
            })
          }
          return jsonResponse({ orders: [fresh] })
        }
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(screen.getByRole('status').textContent).toContain(
        'New order received: Fresh Guest',
      )
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(gets).toBe(3)

      fireEvent.click(screen.getByRole('button', { name: 'Dismiss new order alert' }))
      expect(screen.getByRole('status').textContent).toBe('')
      expect(document.title).toBe('Order queue — Opentap')

      await act(async () => {
        releaseStale(jsonResponse({ orders: [fresh] }))
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('status').textContent).toBe('')
      expect(document.title).toBe('Order queue — Opentap')
    } finally {
      vi.useRealTimers()
    }
  })

  it('applies an overlapping refresh response when latency exceeds the poll interval', async () => {
    vi.useFakeTimers()
    try {
      const fresh = createOrder({ id: 'order-fresh', guest_name: 'Fresh Guest' })
      let gets = 0
      let releaseFirst!: (response: ReturnType<typeof jsonResponse>) => void
      let releaseSecond!: (response: ReturnType<typeof jsonResponse>) => void
      installFetch((url, method) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          gets += 1
          if (gets === 1) return jsonResponse({ orders: [] })
          if (gets === 2) {
            return new Promise<ReturnType<typeof jsonResponse>>((resolve) => {
              releaseFirst = resolve
            })
          }
          if (gets === 3) {
            return new Promise<ReturnType<typeof jsonResponse>>((resolve) => {
              releaseSecond = resolve
            })
          }
          return jsonResponse({ orders: [fresh] })
        }
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(gets).toBe(2)
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(gets).toBe(3)

      await act(async () => {
        await vi.advanceTimersByTimeAsync(500)
        releaseFirst(jsonResponse({ orders: [fresh] }))
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByText('Fresh Guest')).toBeTruthy()
      expect(screen.getByRole('status').textContent).toContain(
        'New order received: Fresh Guest',
      )
      expect(document.title).toBe('1 new order — Order queue — Opentap')

      await act(async () => {
        releaseSecond(jsonResponse({ orders: [fresh] }))
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByText('Fresh Guest')).toBeTruthy()
      expect(document.title).toBe('1 new order — Order queue — Opentap')
    } finally {
      vi.useRealTimers()
    }
  })

  it('retains an unreadable walk-up match when the post-create refresh omits the order', async () => {
    vi.useFakeTimers()
    try {
      const local = createOrder({
        id: 'order-local',
        guest_name: 'Walk-up Guest',
        total_cents: 1100,
        items: [
          {
            id: 'item-margarita',
            drink_id: 'drink-margarita',
            drink_name: 'Margarita',
            unit_price_cents: 1100,
            quantity: 1,
            note: '',
          },
        ],
      })
      const genuine = { ...local, id: 'order-genuine' }
      let posted = false
      let postGets = 0
      let includeGenuine = false
      installFetch((url, method) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          if (!posted) return jsonResponse({ orders: [] })
          postGets += 1
          if (postGets === 1) return jsonResponse({ orders: [] })
          return jsonResponse({
            orders: includeGenuine ? [local, genuine] : [local],
          })
        }
        if (url === '/api/staff/orders' && method === 'POST') {
          posted = true
          return {
            ok: true,
            status: 201,
            json: async () => {
              throw new Error('Unreadable body')
            },
          }
        }
        if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.change(screen.getByLabelText('Guest name (optional)'), {
        target: { value: 'Walk-up Guest' },
      })
      fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
        target: { value: '1' },
      })
      fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(postGets).toBe(1)
      expect(screen.getByRole('status').textContent).toBe('Order added')

      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(postGets).toBe(2)
      expect(screen.getByText('Walk-up Guest')).toBeTruthy()
      expect(screen.getByRole('status').textContent).toBe('Order added')
      expect(document.title).toBe('Order queue — Opentap')

      includeGenuine = true
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(screen.getByRole('status').textContent).toContain(
        'New order received: Walk-up Guest',
      )
      expect(document.title).toBe('1 new order — Order queue — Opentap')
    } finally {
      vi.useRealTimers()
    }
  })

  it('preserves an unresolved walk-up draft when another walk-up is submitted', async () => {
    vi.useFakeTimers()
    try {
      const first = createOrder({
        id: 'order-first',
        guest_name: 'First Walk-up',
        total_cents: 1100,
        items: [
          {
            id: 'item-margarita',
            drink_id: 'drink-margarita',
            drink_name: 'Margarita',
            unit_price_cents: 1100,
            quantity: 1,
            note: '',
          },
        ],
      })
      const second = createOrder({
        id: 'order-second',
        guest_name: 'Second Walk-up',
        total_cents: 1100,
        items: [
          {
            id: 'item-margarita',
            drink_id: 'drink-margarita',
            drink_name: 'Margarita',
            unit_price_cents: 1100,
            quantity: 1,
            note: '',
          },
        ],
      })
      let postCount = 0
      let includeOrders = false
      installFetch((url, method) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          return jsonResponse({ orders: includeOrders ? [first, second] : [] })
        }
        if (url === '/api/staff/orders' && method === 'POST') {
          postCount += 1
          if (postCount === 1) {
            return {
              ok: true,
              status: 201,
              json: async () => {
                throw new Error('Unreadable body')
              },
            }
          }
          return jsonResponse(second, 201)
        }
        if (url === '/api/bars/demo-bar') return jsonResponse(menuPayload)
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.change(screen.getByLabelText('Guest name (optional)'), {
        target: { value: 'First Walk-up' },
      })
      fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
        target: { value: '1' },
      })
      fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('status').textContent).toBe('Order added')

      fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      fireEvent.change(screen.getByLabelText('Guest name (optional)'), {
        target: { value: 'Second Walk-up' },
      })
      fireEvent.change(screen.getByLabelText('Quantity for Margarita'), {
        target: { value: '1' },
      })
      fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('status').textContent).toBe(
        'Order added for Second Walk-up',
      )

      includeOrders = true
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(screen.getByText('First Walk-up')).toBeTruthy()
      expect(screen.getByRole('status').textContent).not.toContain('New order')
      expect(document.title).toBe('Order queue — Opentap')
    } finally {
      vi.useRealTimers()
    }
  })

  it('keeps a new-order alert when an older overlapping refresh resolves late', async () => {
    vi.useFakeTimers()
    try {
      const existing = createOrder({ id: 'order-existing', guest_name: 'Existing Guest' })
      const fresh = createOrder({ id: 'order-fresh', guest_name: 'Fresh Guest' })
      let gets = 0
      let releaseStale!: () => void
      const stale = new Promise<{ orders: unknown[] }>((resolve) => {
        releaseStale = () => resolve({ orders: [existing] })
      })
      installFetch((url, method) => {
        if (url === '/api/staff/me') return jsonResponse(mePayload)
        if (url === '/api/staff/orders' && method === 'GET') {
          gets += 1
          if (gets === 1) return jsonResponse({ orders: [existing] })
          if (gets === 2) {
            return { ok: true, status: 200, json: () => stale } as ReturnType<
              typeof jsonResponse
            >
          }
          return jsonResponse({ orders: [existing, fresh] })
        }
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      })

      renderPage()
      await act(async () => {
        await vi.advanceTimersByTimeAsync(0)
      })
      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(gets).toBe(2)

      await act(async () => {
        await vi.advanceTimersByTimeAsync(3000)
      })
      expect(gets).toBe(3)
      expect(screen.getByRole('status').textContent).toContain(
        'New order received: Fresh Guest',
      )

      await act(async () => {
        releaseStale()
        await vi.advanceTimersByTimeAsync(0)
      })
      expect(screen.getByRole('status').textContent).toContain(
        'New order received: Fresh Guest',
      )
      expect(document.title).toBe('1 new order — Order queue — Opentap')
      expect(screen.getByText('Fresh Guest')).toBeTruthy()
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('StaffQueuePage payment actions', () => {
  const paymentMe = {
    ...mePayload,
    bar: { ...mePayload.bar, payments_enabled: true },
  }

  it('shows Comp and Void and hides Accept and Cancel for unpaid orders when payments are enabled', async () => {
    const order = createOrder({
      id: 'order-unpaid',
      guest_name: 'Unpaid Guest',
      payment_status: 'unpaid',
    })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(paymentMe)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [order] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const card = (await screen.findByText('Unpaid Guest')).closest('li') as HTMLElement
    expect(
      within(card).getByRole('button', { name: 'Comp order for Unpaid Guest' })
        .textContent,
    ).toBe('Comp')
    expect(
      within(card).getByRole('button', { name: 'Void order for Unpaid Guest' })
        .textContent,
    ).toBe('Void')
    expect(
      within(card).getByRole('button', { name: 'Create checkout link' }),
    ).toBeTruthy()
    expect(
      within(card).queryByRole('button', { name: 'Accept order for Unpaid Guest' }),
    ).toBeNull()
    expect(
      within(card).queryByRole('button', { name: 'Cancel order for Unpaid Guest' }),
    ).toBeNull()
  })

  it('hides Void for a ready unpaid order and keeps Mark served and Comp', async () => {
    const order = createOrder({
      id: 'order-ready',
      guest_name: 'Ready Guest',
      status: 'ready',
      payment_status: 'unpaid',
    })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(paymentMe)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [order] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const card = (await screen.findByText('Ready Guest')).closest('li') as HTMLElement
    expect(
      within(card).getByRole('button', { name: 'Comp order for Ready Guest' }),
    ).toBeTruthy()
    expect(
      within(card).getByRole('button', { name: 'Mark served order for Ready Guest' }),
    ).toBeTruthy()
    expect(
      within(card).queryByRole('button', { name: 'Void order for Ready Guest' }),
    ).toBeNull()
  })

  it('hides Cancel for paid positive-total orders', async () => {
    const order = createOrder({
      id: 'order-paid-positive',
      guest_name: 'Paid Guest',
      payment_status: 'paid',
      total_cents: 1200,
    })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(paymentMe)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [order] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const card = (await screen.findByText('Paid Guest')).closest('li') as HTMLElement
    expect(
      within(card).queryByRole('button', { name: 'Cancel order for Paid Guest' }),
    ).toBeNull()
    expect(
      within(card).getByRole('button', { name: 'Accept order for Paid Guest' }),
    ).toBeTruthy()
  })

  it('keeps Cancel for zero-total paid orders', async () => {
    const order = createOrder({
      id: 'order-paid-zero',
      guest_name: 'Free Paid Guest',
      payment_status: 'paid',
      total_cents: 0,
    })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(paymentMe)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [order] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const card = (await screen.findByText('Free Paid Guest')).closest('li') as HTMLElement
    expect(
      within(card).getByRole('button', { name: 'Cancel order for Free Paid Guest' }),
    ).toBeTruthy()
    expect(
      within(card).getByRole('button', { name: 'Accept order for Free Paid Guest' }),
    ).toBeTruthy()
  })

  it('hides Comp and Void when payments are disabled and keeps Accept and Cancel', async () => {
    const order = createOrder({
      id: 'order-unpaid-disabled',
      guest_name: 'Disabled Pay Guest',
      payment_status: 'unpaid',
    })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [order] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const card = (await screen.findByText('Disabled Pay Guest')).closest('li') as HTMLElement
    expect(
      within(card).getByRole('button', { name: 'Accept order for Disabled Pay Guest' }),
    ).toBeTruthy()
    expect(
      within(card).getByRole('button', { name: 'Cancel order for Disabled Pay Guest' }),
    ).toBeTruthy()
    expect(
      within(card).queryByRole('button', { name: 'Comp order for Disabled Pay Guest' }),
    ).toBeNull()
    expect(
      within(card).queryByRole('button', { name: 'Void order for Disabled Pay Guest' }),
    ).toBeNull()
  })

  it('opens a reason dialog and posts the trimmed reason when comping', async () => {
    const order = createOrder({
      id: 'order-comp',
      guest_name: 'Comp Guest',
      payment_status: 'unpaid',
    })
    let current = order
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(paymentMe)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [current] })
      }
      if (url === '/api/staff/orders/order-comp/payment' && method === 'POST') {
        current = { ...current, payment_status: 'comped' }
        return jsonResponse(current)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(
      await screen.findByRole('button', { name: 'Comp order for Comp Guest' }),
    )
    const dialog = screen.getByRole('dialog', { name: 'Comp order for Comp Guest?' })
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Close' }))
    const reason = screen.getByLabelText('Reason (optional)') as HTMLTextAreaElement
    expect(reason.maxLength).toBe(200)
    fireEvent.change(reason, { target: { value: '  spilled drink  ' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm comp' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    await waitFor(() => {
      expect(screen.getByText('Comp Guest').closest('li')?.textContent).toContain(
        'Payment: Comp',
      )
    })
    const card = screen.getByText('Comp Guest').closest('li') as HTMLElement
    expect(
      within(card).queryByRole('button', { name: 'Comp order for Comp Guest' }),
    ).toBeNull()
    expect(
      within(card).queryByRole('button', { name: 'Void order for Comp Guest' }),
    ).toBeNull()
    expect(
      within(card).queryByRole('button', { name: 'Create checkout link' }),
    ).toBeNull()
    expect(
      within(card).getByRole('button', { name: 'Accept order for Comp Guest' }),
    ).toBeTruthy()
    const posts = calls.filter(
      (call) =>
        call.method === 'POST' && call.url === '/api/staff/orders/order-comp/payment',
    )
    expect(posts).toHaveLength(1)
    expect(JSON.parse(posts[0].body ?? '{}')).toEqual({
      action: 'comp',
      reason: 'spilled drink',
    })
  })

  it('opens a reason dialog and posts an empty reason when voiding with blank input', async () => {
    const order = createOrder({
      id: 'order-void',
      guest_name: 'Void Guest',
      payment_status: 'unpaid',
    })
    let current = order
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(paymentMe)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: current.status === 'cancelled' ? [] : [current] })
      }
      if (url === '/api/staff/orders/order-void/payment' && method === 'POST') {
        current = { ...current, status: 'cancelled', payment_status: 'void' }
        return jsonResponse(current)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(
      await screen.findByRole('button', { name: 'Void order for Void Guest' }),
    )
    const dialog = screen.getByRole('dialog', { name: 'Void order for Void Guest?' })
    fireEvent.change(screen.getByLabelText('Reason (optional)'), {
      target: { value: '   ' },
    })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm void' }))
    await waitFor(() => {
      expect(screen.queryByText('Void Guest')).toBeNull()
    })
    const posts = calls.filter(
      (call) =>
        call.method === 'POST' && call.url === '/api/staff/orders/order-void/payment',
    )
    expect(posts).toHaveLength(1)
    expect(JSON.parse(posts[0].body ?? '{}')).toEqual({ action: 'void', reason: '' })
  })

  it('does not post when the reason dialog is closed with Close or Escape and restores focus', async () => {
    const order = createOrder({
      id: 'order-dismiss',
      guest_name: 'Dismiss Guest',
      payment_status: 'unpaid',
    })
    const { calls } = installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(paymentMe)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [order] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const comp = await screen.findByRole('button', {
      name: 'Comp order for Dismiss Guest',
    })
    fireEvent.click(comp)
    expect(
      screen.getByRole('dialog', { name: 'Comp order for Dismiss Guest?' }),
    ).toBeTruthy()
    fireEvent.change(screen.getByLabelText('Reason (optional)'), {
      target: { value: 'oops' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.activeElement).toBe(comp)

    fireEvent.click(comp)
    const dialog = screen.getByRole('dialog', { name: 'Comp order for Dismiss Guest?' })
    expect((screen.getByLabelText('Reason (optional)') as HTMLTextAreaElement).value).toBe('')
    fireEvent.keyDown(dialog, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.activeElement).toBe(comp)

    expect(calls.filter((call) => call.method === 'POST')).toHaveLength(0)
    expect(
      screen.getByRole('button', { name: 'Comp order for Dismiss Guest' }),
    ).toBeTruthy()
    expect(
      screen.getByRole('button', { name: 'Void order for Dismiss Guest' }),
    ).toBeTruthy()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('surfaces the server detail on a 409 payment action and keeps it after refresh', async () => {
    const order = createOrder({
      id: 'order-pay-409',
      guest_name: 'Pay 409 Guest',
      payment_status: 'unpaid',
    })
    let gets = 0
    let posts = 0
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(paymentMe)
      if (url === '/api/staff/orders' && method === 'GET') {
        gets += 1
        return jsonResponse({ orders: [order] })
      }
      if (url === '/api/staff/orders/order-pay-409/payment' && method === 'POST') {
        posts += 1
        if (posts === 1) {
          return jsonResponse({ detail: 'Invalid payment transition' }, 409)
        }
        return jsonResponse({}, 409)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    fireEvent.click(
      await screen.findByRole('button', { name: 'Comp order for Pay 409 Guest' }),
    )
    fireEvent.click(screen.getByRole('button', { name: 'Confirm comp' }))
    expect(await screen.findByRole('alert')).toHaveProperty(
      'textContent',
      'Invalid payment transition',
    )
    await waitFor(() => {
      expect(gets).toBeGreaterThanOrEqual(2)
    })
    expect(screen.getByRole('alert').textContent).toBe('Invalid payment transition')

    const voidButton = screen.getByRole('button', {
      name: 'Void order for Pay 409 Guest',
    }) as HTMLButtonElement
    await waitFor(() => {
      expect(voidButton.disabled).toBe(false)
    })
    fireEvent.click(voidButton)
    fireEvent.click(screen.getByRole('button', { name: 'Confirm void' }))
    await waitFor(() => {
      expect(screen.getByRole('alert').textContent).toBe('Order changed — refreshing')
    })
  })

  it('gives same-name unpaid orders distinct Comp and Void accessible names', async () => {
    const rileyIsoA = '2026-12-26T03:31:47Z'
    const rileyIsoB = '2026-12-26T03:32:14Z'
    const rileyA = createOrder({
      id: 'riley-pay-a',
      guest_name: 'Riley',
      payment_status: 'unpaid',
      created_at: rileyIsoA,
    })
    const rileyB = createOrder({
      id: 'riley-pay-b',
      guest_name: 'Riley',
      payment_status: 'unpaid',
      created_at: rileyIsoB,
    })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(paymentMe)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [rileyA, rileyB] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const compA = await screen.findByRole('button', {
      name: `Comp order for Riley placed ${localTime(rileyIsoA)}`,
    })
    const compB = screen.getByRole('button', {
      name: `Comp order for Riley placed ${localTime(rileyIsoB)}`,
    })
    expect(compA).not.toBe(compB)
    expect(
      screen.getByRole('button', {
        name: `Void order for Riley placed ${localTime(rileyIsoA)}`,
      }),
    ).toBeTruthy()
    expect(
      screen.getByRole('button', {
        name: `Void order for Riley placed ${localTime(rileyIsoB)}`,
      }),
    ).toBeTruthy()

    fireEvent.click(compA)
    expect(
      screen.getByRole('dialog', {
        name: `Comp order for Riley placed ${localTime(rileyIsoA)}?`,
      }),
    ).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    fireEvent.click(compB)
    expect(
      screen.getByRole('dialog', {
        name: `Comp order for Riley placed ${localTime(rileyIsoB)}?`,
      }),
    ).toBeTruthy()
  })
})

describe('StaffQueuePage stale order treatment', () => {
  function hoursAgo(hours: number) {
    return new Date(Date.now() - hours * 60 * 60 * 1000).toISOString()
  }

  it('marks open orders two hours or older as stale with relative age', async () => {
    const staleOrder = createOrder({
      id: 'order-stale',
      guest_name: 'Stale Guest',
      created_at: hoursAgo(8 * 24),
    })
    const boundaryOrder = createOrder({
      id: 'order-boundary',
      guest_name: 'Boundary Guest',
      created_at: hoursAgo(2),
    })
    const freshOrder = createOrder({
      id: 'order-fresh',
      guest_name: 'Fresh Guest',
      created_at: hoursAgo(1),
    })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [staleOrder, boundaryOrder, freshOrder] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const staleCard = (await screen.findByText('Stale Guest')).closest('li')
    expect(staleCard?.classList.contains('queue-card-stale')).toBe(true)
    expect(staleCard?.getAttribute('data-stale')).toBe('true')
    expect(staleCard?.querySelector('.queue-stale-badge')?.textContent).toBe('Stale · 8d old')
    expect(
      within(staleCard as HTMLElement).getByRole('button', {
        name: 'Accept order for Stale Guest',
      }),
    ).toBeTruthy()
    expect(
      within(staleCard as HTMLElement).getByRole('button', {
        name: 'Cancel order for Stale Guest',
      }),
    ).toBeTruthy()

    const boundaryCard = screen.getByText('Boundary Guest').closest('li')
    expect(boundaryCard?.classList.contains('queue-card-stale')).toBe(true)
    expect(boundaryCard?.getAttribute('data-stale')).toBe('true')
    expect(boundaryCard?.querySelector('.queue-stale-badge')?.textContent).toBe('Stale · 2h old')

    const freshCard = screen.getByText('Fresh Guest').closest('li')
    expect(freshCard?.classList.contains('queue-card-stale')).toBe(false)
    expect(freshCard?.getAttribute('data-stale')).toBeNull()
    expect(freshCard?.querySelector('.queue-stale-badge')).toBeNull()
  })

  it('sorts stale orders after fresh orders without changing order within each group', async () => {
    const staleA = createOrder({
      id: 'stale-a',
      guest_name: 'Stale A',
      created_at: hoursAgo(8 * 24),
    })
    const freshA = createOrder({
      id: 'fresh-a',
      guest_name: 'Fresh A',
      created_at: hoursAgo(1),
    })
    const staleB = createOrder({
      id: 'stale-b',
      guest_name: 'Stale B',
      created_at: hoursAgo(3),
    })
    const freshB = createOrder({
      id: 'fresh-b',
      guest_name: 'Fresh B',
      created_at: hoursAgo(0.5),
    })
    installFetch((url, method) => {
      if (url === '/api/staff/me') return jsonResponse(mePayload)
      if (url === '/api/staff/orders' && method === 'GET') {
        return jsonResponse({ orders: [staleA, freshA, staleB, freshB] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await screen.findByText('Stale A')
    const headings = Array.from(
      document.querySelectorAll<HTMLElement>('.queue-list .queue-card h2'),
    ).map((heading) => heading.textContent)
    expect(headings).toEqual(['Fresh A', 'Fresh B', 'Stale A', 'Stale B'])
  })
})
