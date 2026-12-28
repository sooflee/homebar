import { StrictMode } from 'react'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import GuestMenu from '../GuestMenu'
import GuestOrdersPage from '../pages/GuestOrdersPage'

const menuPayload = {
  bar: {
    slug: 'demo-bar',
    name: 'The Home Bar',
    tagline: 'Cocktails, cold beer, good company',
    currency: 'USD',
    payments_enabled: false,
  },
  categories: [{ id: 'cat-classics', name: 'Classics', sort_order: 0 }],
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
  ],
}

type FunnelPayload = Record<string, unknown>

function parseBody(options?: RequestInit): FunnelPayload {
  return JSON.parse(String(options?.body ?? '{}')) as FunnelPayload
}

function installGuestFetch(options: { failAnalytics?: boolean } = {}) {
  const funnelCalls: FunnelPayload[] = []
  const mockFetch = vi.fn((url: string, init?: RequestInit) => {
    if (url === '/api/bars/demo-bar') {
      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => menuPayload,
      })
    }
    if (url === '/api/bars/demo-bar/orders' && init?.method === 'POST') {
      return Promise.resolve({
        ok: true,
        status: 201,
        json: async () => ({ id: 'order-1', status: 'pending', total_cents: 1200 }),
      })
    }
    if (url.startsWith('/api/bars/demo-bar/orders?guest_token=')) {
      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => ({ orders: [] }),
      })
    }
    if (url === '/api/bars/funnel-events') {
      funnelCalls.push(parseBody(init))
      if (options.failAnalytics) {
        return Promise.reject(new Error('analytics down'))
      }
      return Promise.resolve({
        ok: true,
        status: 202,
        json: async () => ({ id: 'event-id' }),
      })
    }
    return Promise.reject(new Error(`unexpected fetch ${url}`))
  })
  vi.stubGlobal('fetch', mockFetch)
  return { funnelCalls, mockFetch }
}

afterEach(() => {
  localStorage.clear()
})

describe('guest funnel events', () => {
  it('GuestMenu emits menu_viewed, cart_opened, order_placed', async () => {
    const { funnelCalls } = installGuestFetch()

    render(
      <StrictMode>
        <MemoryRouter>
          <GuestMenu slug="demo-bar" />
        </MemoryRouter>
      </StrictMode>,
    )

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    await waitFor(() => {
      expect(funnelCalls).toHaveLength(1)
    })
    expect(funnelCalls[0]).toEqual({ event: 'menu_viewed', bar_slug: 'demo-bar' })

    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (1)' }))
    await waitFor(() => {
      expect(funnelCalls).toHaveLength(2)
    })
    expect(funnelCalls[1]).toEqual({ event: 'cart_opened', bar_slug: 'demo-bar' })

    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))
    const status = await screen.findByRole('status', { name: 'Order confirmation' })
    expect(status.textContent).toContain('Order placed')
    await waitFor(() => {
      expect(funnelCalls).toHaveLength(3)
    })
    expect(funnelCalls[2]).toEqual({ event: 'order_placed', bar_slug: 'demo-bar' })

    for (const payload of funnelCalls) {
      expect(Object.keys(payload).sort()).toEqual(['bar_slug', 'event'])
    }
  })

  it('GuestMenu still orders when analytics fails', async () => {
    const { funnelCalls } = installGuestFetch({ failAnalytics: true })

    render(
      <StrictMode>
        <MemoryRouter>
          <GuestMenu slug="demo-bar" />
        </MemoryRouter>
      </StrictMode>,
    )

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (1)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    const status = await screen.findByRole('status', { name: 'Order confirmation' })
    expect(status.textContent).toContain('Order placed')
    await waitFor(() => {
      expect(funnelCalls).toHaveLength(3)
    })
  })

  it('GuestOrdersPage emits orders_viewed once on load', async () => {
    const { funnelCalls } = installGuestFetch()

    render(
      <StrictMode>
        <MemoryRouter initialEntries={['/b/demo-bar/orders']}>
          <Routes>
            <Route path="/b/:slug/orders" element={<GuestOrdersPage />} />
          </Routes>
        </MemoryRouter>
      </StrictMode>,
    )

    await screen.findByRole('heading', { level: 1, name: 'Your orders' })
    await waitFor(() => {
      expect(funnelCalls).toHaveLength(1)
    })
    await Promise.resolve()
    expect(funnelCalls).toEqual([{ event: 'orders_viewed', bar_slug: 'demo-bar' }])
  })
})
