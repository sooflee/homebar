import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import GuestMenu from '../GuestMenu'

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
  ],
}

describe('GuestMenu', () => {
  it('renders grouped menu with prices, sold out, and free items', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => menuPayload,
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    expect(mockFetch).toHaveBeenCalledWith('/api/bars/demo-bar')

    expect(
      await screen.findByRole('heading', { level: 1, name: 'The Home Bar' }),
    ).toBeTruthy()
    expect(screen.getByRole('heading', { level: 2, name: 'Classics' })).toBeTruthy()
    expect(screen.getByRole('heading', { level: 2, name: 'Beer & Wine' })).toBeTruthy()

    const negroni = screen.getByText('Negroni').closest('li')
    expect(negroni?.textContent).toContain('$12.00')

    const lager = screen.getByText('House Lager').closest('li')
    expect(lager?.textContent).toContain('Sold out')

    const water = screen.getByText('Sparkling Water').closest('li')
    expect(water?.textContent).toContain('Free')

    const cartButton = screen.getByRole('button', { name: 'Cart' }) as HTMLButtonElement
    expect(cartButton.disabled).toBe(true)
  })
})
