import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import AdminPage from '../pages/AdminPage'

function adminPayload(slug = 'demo-bar') {
  return {
    user: { id: 'u1', email: 'host@example.com', role: 'admin', bar_id: 'b1' },
    bar: {
      id: 'b1',
      slug,
      name: 'The Home Bar',
      tagline: '',
      currency: 'USD',
      payments_enabled: false,
    },
  }
}

describe('AdminPage', () => {
  it('admin dashboard links to menu management without coming-soon copy', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => ({
          user: { id: 'u1', email: 'host@example.com', role: 'admin', bar_id: 'b1' },
          bar: {
            id: 'b1',
            slug: 'demo-bar',
            name: 'The Home Bar',
            tagline: '',
            currency: 'USD',
            payments_enabled: false,
          },
        }),
      }),
    )

    render(
      <MemoryRouter>
        <AdminPage />
      </MemoryRouter>,
    )

    const nav = await screen.findByRole('navigation', { name: 'Admin sections' })
    const menuLink = within(nav).getByRole('link', { name: 'Menu management' })
    expect(menuLink.getAttribute('href')).toBe('/staff/menu')
    expect(screen.queryByText('Menu management is coming soon.')).toBeNull()
    expect(screen.queryByRole('heading', { name: 'Coming soon' })).toBeNull()
  })

  it('shows a host quick start card with ordered links', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => adminPayload(),
      }),
    )

    render(
      <MemoryRouter>
        <AdminPage />
      </MemoryRouter>,
    )

    const quickStart = await screen.findByRole('region', { name: 'Host quick start' })
    expect(
      within(quickStart).getByRole('heading', { name: 'Host quick start' }),
    ).toBeTruthy()
    const list = within(quickStart).getByRole('list')
    const items = within(list).getAllByRole('listitem')
    expect(items).toHaveLength(3)

    const shareLink = within(items[0]).getByRole('link', {
      name: 'Share guest link and QR code',
    })
    expect(shareLink.getAttribute('href')).toBe('#guest-menu-link')
    const shiftCodeLink = within(items[1]).getByRole('link', {
      name: 'Create a shift code',
    })
    expect(shiftCodeLink.getAttribute('href')).toBe('/admin/shift-codes')
    const guestMenuLink = within(items[2]).getByRole('link', {
      name: 'Open the guest menu',
    })
    expect(guestMenuLink.getAttribute('href')).toBe('/b/demo-bar')

    const nav = screen.getByRole('navigation', { name: 'Admin sections' })
    const logout = screen.getByRole('button', { name: 'Log out' })
    expect(
      nav.compareDocumentPosition(quickStart) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
    expect(
      quickStart.compareDocumentPosition(logout) & Node.DOCUMENT_POSITION_FOLLOWING,
    ).toBeTruthy()
  })

  it('quick start guest menu link encodes the bar slug', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => adminPayload('my bar'),
      }),
    )

    render(
      <MemoryRouter>
        <AdminPage />
      </MemoryRouter>,
    )

    const quickStart = await screen.findByRole('region', { name: 'Host quick start' })
    const guestMenuLink = within(quickStart).getByRole('link', {
      name: 'Open the guest menu',
    })
    expect(guestMenuLink.getAttribute('href')).toBe('/b/my%20bar')
  })

  it('links directly to the order queue', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: async () => ({
          user: { id: 'u1', email: 'host@example.com', role: 'admin', bar_id: 'b1' },
          bar: {
            id: 'b1',
            slug: 'demo-bar',
            name: 'The Home Bar',
            tagline: '',
            currency: 'USD',
            payments_enabled: false,
          },
        }),
      }),
    )

    render(
      <MemoryRouter>
        <AdminPage />
      </MemoryRouter>,
    )

    const nav = await screen.findByRole('navigation', { name: 'Admin sections' })
    const queueLink = within(nav).getByRole('link', { name: 'Order queue' })
    expect(queueLink.tagName).toBe('A')
    expect(queueLink.getAttribute('href')).toBe('/staff/queue')
  })

  it('retries a transient /api/auth/me failure in place', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, status: 503, json: async () => ({}) })
      .mockResolvedValueOnce({ ok: true, status: 200, json: async () => adminPayload() })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <MemoryRouter initialEntries={['/admin']}>
        <AdminPage />
      </MemoryRouter>,
    )

    expect(await screen.findByRole('heading', { name: 'Could not load admin' })).toBeTruthy()
    expect(
      screen.getByText("We couldn't check your session. Please try again."),
    ).toBeTruthy()
    const loginLink = screen.getByRole('link', { name: 'Back to log in' })
    expect(loginLink.getAttribute('href')).toBe('/login')
    const retry = screen.getByRole('button', { name: 'Retry' })
    expect(fetchMock).toHaveBeenCalledTimes(1)

    fireEvent.click(retry)

    expect(screen.getByText('Loading admin…')).toBeTruthy()
    expect(
      await screen.findByRole('navigation', { name: 'Admin sections' }),
    ).toBeTruthy()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(fetchMock).toHaveBeenNthCalledWith(2, '/api/auth/me')
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
  })

  it('redirects to login when a retry responds with 401', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce({ ok: false, status: 503, json: async () => ({}) })
      .mockResolvedValueOnce({ ok: false, status: 401, json: async () => ({}) })
    vi.stubGlobal('fetch', fetchMock)

    render(
      <MemoryRouter initialEntries={['/admin']}>
        <Routes>
          <Route path="/admin" element={<AdminPage />} />
          <Route path="/login" element={<p>Login screen</p>} />
        </Routes>
      </MemoryRouter>,
    )

    fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))

    await waitFor(() => {
      expect(screen.getByText('Login screen')).toBeTruthy()
    })
    expect(screen.queryByRole('button', { name: 'Retry' })).toBeNull()
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })
})
