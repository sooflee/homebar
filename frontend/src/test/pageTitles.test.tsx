import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import GuestMenu from '../GuestMenu'
import GuestOrdersPage from '../pages/GuestOrdersPage'
import LandingPage from '../pages/LandingPage'
import LoginPage from '../pages/LoginPage'
import NotFoundPage from '../pages/NotFoundPage'
import SignupPage from '../pages/SignupPage'
import StaffLoginPage from '../pages/StaffLoginPage'
import { formatPageTitle, usePageTitle } from '../usePageTitle'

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

afterEach(() => {
  document.title = 'Opentap'
  localStorage.clear()
})

describe('usePageTitle', () => {
  it('formats titles with an em dash suffix', () => {
    expect(formatPageTitle('Order queue')).toBe('Order queue — Opentap')
  })

  it('usePageTitle sets and updates document.title', () => {
    function Probe({ title }: { title: string }) {
      usePageTitle(title)
      return null
    }

    const { rerender } = render(<Probe title="Staff sign in" />)
    expect(document.title).toBe('Staff sign in — Opentap')

    rerender(<Probe title="Order queue" />)
    expect(document.title).toBe('Order queue — Opentap')
  })

  it('landing, not-found, staff login, and host auth pages set page-specific titles', () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) }))

    const cases = [
      { element: <LandingPage />, title: 'Restaurant ordering — Opentap' },
      { element: <NotFoundPage />, title: 'Page not found — Opentap' },
      { element: <StaffLoginPage />, title: 'Staff sign in — Opentap' },
      { element: <LoginPage />, title: 'Log in — Opentap' },
      { element: <SignupPage />, title: 'Create your restaurant — Opentap' },
    ]

    for (const { element, title } of cases) {
      cleanup()
      render(<MemoryRouter>{element}</MemoryRouter>)
      expect(document.title).toBe(title)
    }
  })

  it('guest menu page title reflects loaded bar name and not-found state', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => menuPayload,
      }),
    )

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    expect(document.title).toBe('Loading menu — Opentap')
    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    await waitFor(() => expect(document.title).toBe('The Home Bar menu — Opentap'))

    cleanup()
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: false,
        status: 404,
        json: async () => ({ detail: 'Bar not found' }),
      }),
    )

    render(
      <MemoryRouter>
        <GuestMenu slug="does-not-exist" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'Restaurant not found' })
    await waitFor(() => expect(document.title).toBe('Restaurant not found — Opentap'))
  })

  it('guest orders page title reflects ready and not-found states', async () => {
    localStorage.setItem('homebar_guest_token', 'secret-token')
    vi.stubGlobal(
      'fetch',
      vi.fn((url: string) => {
        if (url === '/api/bars/demo-bar') {
          return Promise.resolve({ ok: true, status: 200, json: async () => menuPayload })
        }
        if (url.startsWith('/api/bars/demo-bar/orders?guest_token=')) {
          return Promise.resolve({
            ok: true,
            status: 200,
            json: async () => ({ orders: [] }),
          })
        }
        return Promise.resolve({ ok: true, status: 202, json: async () => ({}) })
      }),
    )

    render(
      <MemoryRouter initialEntries={['/b/demo-bar/orders']}>
        <Routes>
          <Route path="/b/:slug/orders" element={<GuestOrdersPage />} />
        </Routes>
      </MemoryRouter>,
    )

    expect(document.title).toBe('Loading orders — Opentap')
    await screen.findByRole('heading', { level: 1, name: 'Your orders' })
    await waitFor(() => expect(document.title).toBe('Your orders — Opentap'))

    cleanup()
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: false,
        status: 404,
        json: async () => ({ detail: 'Bar not found' }),
      }),
    )

    render(
      <MemoryRouter initialEntries={['/b/does-not-exist/orders']}>
        <Routes>
          <Route path="/b/:slug/orders" element={<GuestOrdersPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'Restaurant not found' })
    await waitFor(() => expect(document.title).toBe('Restaurant not found — Opentap'))
  })
})
