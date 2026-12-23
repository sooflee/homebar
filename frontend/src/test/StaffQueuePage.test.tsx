import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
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
  handler: (url: string, method: string, body?: string) => ReturnType<typeof jsonResponse>,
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
    expect(screen.getByRole('alert').textContent).toBe('Not signed in')
    const link = screen.getByRole('link', { name: 'Staff sign in' })
    expect(link.getAttribute('href')).toBe('/staff')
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
    fireEvent.click(screen.getByRole('button', { name: 'Accept' }))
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
})

describe('StaffQueuePage walk-up order form', () => {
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
    await screen.findByRole('heading', { level: 1, name: 'Order queue' })
    fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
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
    await screen.findByRole('heading', { level: 1, name: 'Order queue' })
    fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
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
    expect(card?.querySelector('.queue-note')?.textContent).toBe('Table 3')
    expect(card?.querySelector('.queue-item-note')?.textContent).toBe('No ice, extra lime')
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
    await screen.findByRole('heading', { level: 1, name: 'Order queue' })
    fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Negroni')

    fireEvent.change(screen.getByLabelText('Guest name (optional)'), {
      target: { value: 'Retry Guest' },
    })
    fireEvent.change(screen.getByLabelText('Quantity for Negroni'), {
      target: { value: '1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe('Drink is not available')
    expect(screen.getByRole('heading', { level: 2, name: 'New walk-up order' })).toBeTruthy()
    expect((screen.getByLabelText('Guest name (optional)') as HTMLInputElement).value).toBe(
      'Retry Guest',
    )
    expect((screen.getByLabelText('Quantity for Negroni') as HTMLInputElement).value).toBe('1')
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
    await screen.findByRole('heading', { level: 1, name: 'Order queue' })
    fireEvent.click(screen.getByRole('button', { name: 'New walk-up order' }))
    await screen.findByText('Negroni')
    fireEvent.change(screen.getByLabelText('Quantity for Negroni'), {
      target: { value: '1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Submit order' }))

    expect(await screen.findByRole('alert')).toBeTruthy()
    expect(screen.getByText('Not signed in')).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Staff sign in' })).toBeTruthy()
  })
})
