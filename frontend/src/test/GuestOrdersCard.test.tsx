import { act, render } from '@testing-library/react'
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

type EventSpec = { status: string; actor_role: string }

function makeOrder(id: string, guestName: string, events: EventSpec[] = []) {
  return {
    id,
    guest_name: guestName,
    status: 'preparing',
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
    status_history: events.map((event, index) => ({
      id: `event-${id}-${index}`,
      status: event.status,
      actor_role: event.actor_role,
      created_at: '2026-12-21T00:10:00Z',
    })),
  }
}

function installFetch(orders: unknown[], paymentsEnabled = false) {
  const payload = {
    ...menuPayload,
    bar: { ...menuPayload.bar, payments_enabled: paymentsEnabled },
  }
  const mockFetch = vi.fn((url: string) => {
    if (url === '/api/bars/demo-bar') {
      return Promise.resolve({ ok: true, status: 200, json: async () => payload })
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
  return mockFetch
}

async function renderOrders(orders: unknown[], paymentsEnabled = false) {
  localStorage.setItem('homebar_guest_token', 'secret-token')
  installFetch(orders, paymentsEnabled)
  const result = render(
    <MemoryRouter initialEntries={['/b/demo-bar/orders']}>
      <Routes>
        <Route path="/b/:slug/orders" element={<GuestOrdersPage />} />
      </Routes>
    </MemoryRouter>,
  )
  await act(async () => {})
  return result
}

afterEach(() => {
  localStorage.clear()
})

describe('GuestOrdersPage order card', () => {
  it('shows the entered guest name in the order card header', async () => {
    const { container } = await renderOrders([makeOrder('order-1', 'Alex')])

    const header = container.querySelector('.order-card-header')
    expect(header?.textContent).toContain('Alex')
    const name = container.querySelector('.order-guest-name')
    expect(name?.textContent).toBe('Alex')
  })

  it('falls back to Guest when guest_name is empty or whitespace', async () => {
    const { container } = await renderOrders([
      makeOrder('order-1', ''),
      makeOrder('order-2', '   '),
    ])

    const names = Array.from(container.querySelectorAll('.order-guest-name')).map(
      (node) => node.textContent,
    )
    expect(names).toEqual(['Guest', 'Guest'])
  })

  it('labels per-item notes with the Note prefix', async () => {
    const order = makeOrder('order-1', 'Alex')
    order.note = 'No ice please'
    order.items = [
      { ...order.items[0], id: 'item-1', note: 'extra orange' },
      {
        ...order.items[0],
        id: 'item-2',
        drink_name: 'Margarita',
        drink_id: 'drink-margarita',
        note: '',
      },
    ]
    const { container } = await renderOrders([order])

    const itemNotes = container.querySelectorAll('.order-item-note')
    expect(itemNotes).toHaveLength(1)
    expect(itemNotes[0].textContent).toBe('Note: extra orange')
    expect(container.querySelector('.order-note')?.textContent).toBe('Note: No ice please')
  })

  it('hides payment status when payments are disabled', async () => {
    const order = makeOrder('order-1', 'Alex')
    order.payment_status = 'unpaid'
    const { container } = await renderOrders([order], false)

    expect(container.querySelectorAll('.order-payment')).toHaveLength(0)
    expect(container.textContent).not.toContain('Payment:')
  })

  it('shows labeled payment status on order cards when payments are enabled', async () => {
    const statuses = ['unpaid', 'paid', 'comped', 'void', 'not_required', 'refunded']
    const orders = statuses.map((paymentStatus, index) => {
      const order = makeOrder(`order-${index}`, `Guest ${index}`)
      order.payment_status = paymentStatus
      return order
    })
    const { container } = await renderOrders(orders, true)

    const labels = Array.from(container.querySelectorAll('.order-payment')).map(
      (node) => node.textContent,
    )
    expect(labels).toEqual([
      'Payment: Unpaid',
      'Payment: Paid',
      'Payment: Comp',
      'Payment: Void',
      'Payment: Not required',
      'Payment: refunded',
    ])
  })

  it('humanizes status history actor roles with labeled phrases', async () => {
    const { container } = await renderOrders([
      makeOrder('order-1', 'Alex', [
        { status: 'pending', actor_role: 'guest' },
        { status: 'accepted', actor_role: 'guest' },
        { status: 'pending', actor_role: 'staff' },
        { status: 'preparing', actor_role: 'staff' },
        { status: 'accepted', actor_role: 'server' },
        { status: 'ready', actor_role: 'bartender' },
        { status: 'served', actor_role: 'admin' },
        { status: 'preparing', actor_role: 'robot' },
        { status: 'preparing', actor_role: '' },
      ]),
    ])

    const actors = Array.from(container.querySelectorAll('.order-history-actor')).map(
      (node) => node.textContent,
    )
    expect(actors).toEqual([
      'Placed by you',
      'Updated by you',
      'Placed by staff',
      'Updated by staff',
      'Updated by staff',
      'Updated by staff',
      'Updated by staff',
      'Updated',
      'Updated',
    ])
  })
})
