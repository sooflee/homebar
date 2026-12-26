import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import AdminPage from '../pages/AdminPage'

function adminPayload() {
  return {
    user: { id: 'u1', email: 'host@example.com', role: 'admin', bar_id: 'b1' },
    bar: {
      id: 'b1',
      slug: 'demo-bar',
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

  it('shows a host quick-start card with the three party setup steps', async () => {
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

    const region = await screen.findByRole('region', { name: 'Host quick-start' })
    expect(within(region).getByText('Three things to do before guests arrive:')).toBeTruthy()
    expect(within(region).getByText('Share the guest menu')).toBeTruthy()
    expect(
      within(region).getByText('Copy the guest link or let guests scan the QR code.'),
    ).toBeTruthy()
    expect(within(region).getByText('Create a shift code', { selector: 'strong' })).toBeTruthy()
    expect(
      within(region).getByText(
        'Give staff a shift code so they can sign in to the queue and menu.',
      ),
    ).toBeTruthy()
    expect(within(region).getByText('Open the guest menu')).toBeTruthy()
    expect(
      within(region).getByText('Preview exactly what guests see on their phones.'),
    ).toBeTruthy()

    expect(
      within(region).getByRole('link', { name: 'Guest link and QR' }).getAttribute('href'),
    ).toBe('#guest-menu-share')
    expect(
      within(region).getByRole('link', { name: 'Create a shift code' }).getAttribute('href'),
    ).toBe('/admin/shift-codes')
    expect(
      within(region).getByRole('link', { name: 'Open guest menu' }).getAttribute('href'),
    ).toBe('/b/demo-bar')
    expect(document.getElementById('guest-menu-share')).toBeTruthy()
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
