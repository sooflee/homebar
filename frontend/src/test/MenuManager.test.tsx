import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import MenuManager from '../MenuManager'

type MePayload = {
  bar: { name: string; currency: string }
  role?: string
}

type Call = { url: string; method: string }

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  }
}

function installFetch(
  me: MePayload,
  options: { signOutRejects?: boolean } = {},
) {
  const calls: Call[] = []
  const mockFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = (init?.method ?? 'GET').toUpperCase()
    calls.push({ url, method })
    if (url === '/api/staff/me') return jsonResponse(me)
    if (url === '/api/staff/menu/categories') return jsonResponse({ categories: [] })
    if (url === '/api/staff/menu/drinks') return jsonResponse({ drinks: [] })
    if (url === '/api/staff/session' && method === 'DELETE') {
      if (options.signOutRejects) throw new Error('network down')
      return jsonResponse(null, 204)
    }
    if (url === '/api/auth/logout' && method === 'POST') {
      if (options.signOutRejects) throw new Error('network down')
      return jsonResponse(null, 204)
    }
    throw new Error(`Unexpected fetch: ${method} ${url}`)
  })
  vi.stubGlobal('fetch', mockFetch)
  return { calls }
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/staff/menu']}>
      <Routes>
        <Route path="/staff/menu" element={<MenuManager />} />
        <Route path="/staff" element={<h1>Staff sign in</h1>} />
        <Route path="/login" element={<h1>Log in</h1>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('MenuManager header navigation and sign out', () => {
  it('shows Order queue navigation and signs out a staff session', async () => {
    const { calls } = installFetch({ bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' })
    renderPage()

    await screen.findByRole('heading', { name: 'Menu manager' })
    const queueLink = screen.getByRole('link', { name: 'Order queue' })
    expect(queueLink.getAttribute('href')).toBe('/staff/queue')

    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    await screen.findByRole('heading', { name: 'Staff sign in' })

    expect(calls).toContainEqual({ url: '/api/staff/session', method: 'DELETE' })
    expect(calls.some((call) => call.url === '/api/auth/logout')).toBe(false)
  })

  it('signs out an admin session via the admin logout endpoint', async () => {
    const { calls } = installFetch({ bar: { name: 'Admin Bar', currency: 'USD' }, role: 'admin' })
    renderPage()

    await screen.findByRole('heading', { name: 'Menu manager' })
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    await screen.findByRole('heading', { name: 'Log in' })

    expect(calls).toContainEqual({ url: '/api/auth/logout', method: 'POST' })
    expect(calls.some((call) => call.url === '/api/staff/session')).toBe(false)
  })

  it('still navigates when the sign-out request fails', async () => {
    installFetch({ bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' }, {
      signOutRejects: true,
    })
    renderPage()

    await screen.findByRole('heading', { name: 'Menu manager' })
    fireEvent.click(screen.getByRole('button', { name: 'Sign out' }))
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: 'Staff sign in' })).toBeTruthy()
    })
  })
})
