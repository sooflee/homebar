import { render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import AdminPage from '../pages/AdminPage'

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
})
