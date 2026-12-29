import { fireEvent, render, screen, waitFor } from '@testing-library/react'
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
