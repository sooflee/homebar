import { act, render, screen } from '@testing-library/react'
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

function makeOrder(id: string, status: string, guestName = 'Alex') {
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

function installFetch(getOrders: () => unknown[]) {
  const mockFetch = vi.fn((url: string) => {
    if (url === '/api/bars/demo-bar') {
      return Promise.resolve({ ok: true, status: 200, json: async () => menuPayload })
    }
    if (url.startsWith('/api/bars/demo-bar/orders?guest_token=')) {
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
  return mockFetch
}

function renderOrders() {
  return render(
    <MemoryRouter initialEntries={['/b/demo-bar/orders']}>
      <Routes>
        <Route path="/b/:slug/orders" element={<GuestOrdersPage />} />
      </Routes>
    </MemoryRouter>,
  )
}

async function flushTimers(ms = 0) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(ms)
  })
}

afterEach(() => {
  vi.useRealTimers()
  localStorage.clear()
})

describe('GuestOrdersPage live region', () => {
  it('has no announcement on initial load', async () => {
    vi.useFakeTimers()
    localStorage.setItem('homebar_guest_token', 'secret-token')
    installFetch(() => [makeOrder('order-1', 'preparing')])

    renderOrders()
    await flushTimers()

    expect(screen.getByRole('heading', { name: 'Your orders' })).toBeTruthy()
    const liveRegion = screen.getByRole('status', { name: 'Order status updates' })
    expect(liveRegion.textContent).toBe('')
  })

  it('announces a polled status change with the order name and new status', async () => {
    vi.useFakeTimers()
    localStorage.setItem('homebar_guest_token', 'secret-token')
    let orders = [makeOrder('order-1', 'preparing')]
    installFetch(() => orders)

    renderOrders()
    await flushTimers()
    const liveRegion = screen.getByRole('status', { name: 'Order status updates' })
    expect(liveRegion.textContent).toBe('')

    orders = [makeOrder('order-1', 'ready')]
    await flushTimers(3000)
    expect(liveRegion.textContent).toBe('Order for Alex (Negroni × 1): Ready')

    await flushTimers(3000)
    expect(liveRegion.textContent).toBe('Order for Alex (Negroni × 1): Ready')
  })

  it('does not announce unchanged polls or newly appearing orders', async () => {
    vi.useFakeTimers()
    localStorage.setItem('homebar_guest_token', 'secret-token')
    let orders: unknown[] = [makeOrder('order-1', 'preparing')]
    installFetch(() => orders)

    renderOrders()
    await flushTimers()
    const liveRegion = screen.getByRole('status', { name: 'Order status updates' })
    expect(liveRegion.textContent).toBe('')

    orders = [makeOrder('order-1', 'preparing'), makeOrder('order-2', 'pending')]
    await flushTimers(3000)
    expect(liveRegion.textContent).toBe('')
  })
})
