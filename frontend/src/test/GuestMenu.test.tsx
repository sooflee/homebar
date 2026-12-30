import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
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
      id: 'drink-margarita',
      category_id: 'cat-classics',
      name: 'Margarita',
      description: 'Tequila, lime, triple sec',
      price_cents: 1100,
      image_url: null,
      is_available: true,
      sort_order: 1,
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
    expect(screen.getByRole('heading', { level: 2, name: 'Drinks' })).toBeTruthy()
    expect(screen.getByRole('heading', { level: 3, name: 'Classics' })).toBeTruthy()
    expect(screen.getByRole('heading', { level: 3, name: 'Beer & Wine' })).toBeTruthy()

    const negroni = screen.getByText('Negroni').closest('li')
    expect(negroni?.textContent).toContain('$12.00')

    const lager = screen.getByText('House Lager').closest('li')
    expect(lager?.textContent).toContain('Sold out')

    const water = screen.getByText('Sparkling Water').closest('li')
    expect(water?.textContent).toContain('Free')

    const cartButton = screen.getByRole('button', { name: 'Cart' }) as HTMLButtonElement
    expect(cartButton.disabled).toBe(true)
  })

  it('renders food and drink sections with clear labels', async () => {
    const mixedMenu = {
      ...menuPayload,
      drinks: [
        ...menuPayload.drinks,
        {
          id: 'dish-fries',
          category_id: 'cat-beer-wine',
          name: 'Truffle Fries',
          description: 'Parmesan and herbs',
          price_cents: 800,
          image_url: null,
          is_available: true,
          sort_order: 2,
          kind: 'food',
        },
      ],
    }
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => mixedMenu,
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    const foodHeading = await screen.findByRole('heading', { level: 2, name: 'Food' })
    const drinksHeading = screen.getByRole('heading', { level: 2, name: 'Drinks' })
    expect(foodHeading.compareDocumentPosition(drinksHeading) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
    const fries = screen.getByText('Truffle Fries').closest('li')
    expect(fries?.textContent).toContain('$8.00')
  })

  it('shows a polite empty state when the bar has no drinks', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        ...menuPayload,
        categories: [{ id: 'cat-classics', name: 'Classics', sort_order: 0 }],
        drinks: [],
      }),
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    expect(
      await screen.findByRole('heading', { level: 1, name: 'The Home Bar' }),
    ).toBeTruthy()
    expect(
      screen.getByText('No menu items yet — check back soon.'),
    ).toBeTruthy()
    expect(screen.queryByRole('heading', { level: 3, name: 'Classics' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Cart' })).toBeNull()
  })

  it('shows the empty state when the bar has neither categories nor drinks', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        ...menuPayload,
        categories: [],
        drinks: [],
      }),
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    expect(
      await screen.findByRole('heading', { level: 1, name: 'The Home Bar' }),
    ).toBeTruthy()
    expect(
      screen.getByText('No menu items yet — check back soon.'),
    ).toBeTruthy()
    expect(screen.queryByRole('heading', { level: 2 })).toBeNull()
    expect(screen.queryByRole('listitem')).toBeNull()
    expect(screen.queryByRole('button', { name: /^Cart/ })).toBeNull()
  })

  it('still renders all-sold-out menus instead of the empty state', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({
        ...menuPayload,
        drinks: menuPayload.drinks.map((drink) => ({ ...drink, is_available: false })),
      }),
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    expect(
      await screen.findByRole('heading', { level: 1, name: 'The Home Bar' }),
    ).toBeTruthy()
    expect(
      screen.queryByText('No menu items yet — check back soon.'),
    ).toBeNull()
    expect(screen.getByText('Negroni')).toBeTruthy()
    expect(screen.getAllByText('Sold out').length).toBeGreaterThan(0)
    const cartButton = screen.getByRole('button', { name: 'Cart' }) as HTMLButtonElement
    expect(cartButton.disabled).toBe(true)
  })

  it('shows a formatted status, link to live status, and dismisses on Back to menu', async () => {
    const mockFetch = vi.fn().mockImplementation((url: string) => {
      if (url === '/api/bars/demo-bar') {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => menuPayload,
        })
      }
      if (url === '/api/bars/demo-bar/orders') {
        return Promise.resolve({
          ok: true,
          status: 201,
          json: async () => ({ id: 'order-1', status: 'pending', total_cents: 1200 }),
        })
      }
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (1)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    const status = await screen.findByRole('status', { name: 'Order confirmation' })
    expect(status.textContent).toContain('Status: Pending')
    expect(status.querySelector('.order-success-guest')).toBeNull()
    expect(status.querySelector('.order-success-items')).toBeNull()
    expect(status.querySelector('.order-success-note')).toBeNull()
    const track = within(status).getByRole('link', { name: 'Track order' })
    expect(track.getAttribute('href')).toBe('/b/demo-bar/orders')

    fireEvent.click(within(status).getByRole('button', { name: 'Back to menu' }))
    await waitFor(() => {
      expect(
        screen.queryByRole('status', { name: 'Order confirmation' }),
      ).toBeNull()
    })
  })

  it('shows guest name, ordered drinks, per-item notes, and order note on the confirmation card', async () => {
    const mockFetch = vi.fn().mockImplementation((url: string) => {
      if (url === '/api/bars/demo-bar') {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => menuPayload,
        })
      }
      if (url === '/api/bars/demo-bar/orders') {
        return Promise.resolve({
          ok: true,
          status: 201,
          json: async () => ({
            id: 'order-1',
            guest_name: 'Riley',
            status: 'pending',
            total_cents: 3600,
            note: 'For the patio',
            items: [
              {
                id: 'i1',
                drink_id: 'drink-negroni',
                drink_name: 'Negroni',
                unit_price_cents: 1200,
                quantity: 1,
                note: 'no ice',
              },
              {
                id: 'i2',
                drink_id: 'drink-margarita',
                drink_name: 'Margarita',
                unit_price_cents: 1200,
                quantity: 2,
                note: '',
              },
            ],
          }),
        })
      }
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    fireEvent.click(screen.getByRole('button', { name: 'Add Margarita' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (2)' }))
    fireEvent.change(screen.getByLabelText('Note for Negroni (optional)'), {
      target: { value: 'no ice' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Increase Margarita' }))
    fireEvent.change(screen.getByLabelText('Name (optional)'), {
      target: { value: 'Riley' },
    })
    fireEvent.change(screen.getByLabelText('Order note (optional)'), {
      target: { value: 'For the patio' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    const status = await screen.findByRole('status', { name: 'Order confirmation' })
    expect(status.textContent).toContain('Guest: Riley')
    expect(status.textContent).toContain('Status: Pending')
    expect(status.textContent).toContain('Total: $36.00')
    expect(status.textContent).toContain('Note: For the patio')

    const negroniItem = within(status).getByText('1 × Negroni').closest('li')
    expect(negroniItem?.textContent).toContain('Note: no ice')
    const margaritaItem = within(status).getByText('2 × Margarita').closest('li')
    expect(margaritaItem?.textContent).not.toContain('Note: no ice')
    expect(within(status).getAllByText('Note: no ice')).toHaveLength(1)

    const track = within(status).getByRole('link', { name: 'Track order' })
    expect(track.getAttribute('href')).toBe('/b/demo-bar/orders')
    expect(within(status).getByRole('button', { name: 'Back to menu' })).toBeTruthy()
  })

  it.each([
    {
      label: 'non-array items',
      body: {
        id: 'order-1',
        status: 'pending',
        total_cents: 1200,
        guest_name: 42,
        note: null,
        items: 'bad',
      },
      expectedItems: [] as string[],
    },
    {
      label: 'invalid entries mixed with valid ones',
      body: {
        id: 'order-1',
        status: 'pending',
        total_cents: 1200,
        items: [
          'bad',
          { drink_name: 'Negroni', quantity: 1, note: 7 },
          { drink_name: 'Ghost', quantity: 0, note: '' },
          { drink_name: 'No note', quantity: 2 },
        ],
      },
      expectedItems: ['1 × Negroni', '2 × No note'],
    },
  ])('ignores malformed confirmation fields ($label)', async ({ body, expectedItems }) => {
    const mockFetch = vi.fn().mockImplementation((url: string) => {
      if (url === '/api/bars/demo-bar') {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => menuPayload,
        })
      }
      if (url === '/api/bars/demo-bar/orders') {
        return Promise.resolve({
          ok: true,
          status: 201,
          json: async () => body,
        })
      }
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (1)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    const status = await screen.findByRole('status', { name: 'Order confirmation' })
    expect(status.textContent).toContain('Status: Pending')
    expect(status.querySelector('.order-success-guest')).toBeNull()
    expect(status.querySelector('.order-success-note')).toBeNull()
    for (const expected of expectedItems) {
      expect(status.textContent).toContain(expected)
    }
    if (expectedItems.length === 0) {
      expect(status.querySelector('.order-success-items')).toBeNull()
    } else {
      expect(within(status).getByText('1 × Negroni').closest('li')?.textContent).not.toContain(
        'Note:',
      )
      expect(status.textContent).not.toContain('Ghost')
    }
  })

  it('sends a trimmed per-item note on each cart line and resets notes after ordering', async () => {
    const bodies: Record<string, unknown>[] = []
    const mockFetch = vi.fn().mockImplementation((url: string, init?: RequestInit) => {
      if (url === '/api/bars/demo-bar') {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => menuPayload,
        })
      }
      if (url === '/api/bars/demo-bar/orders') {
        if (init?.method === 'POST') {
          bodies.push(JSON.parse(String(init.body)) as Record<string, unknown>)
        }
        return Promise.resolve({
          ok: true,
          status: 201,
          json: async () => ({ id: 'order-1', status: 'pending', total_cents: 2300 }),
        })
      }
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    fireEvent.click(screen.getByRole('button', { name: 'Add Margarita' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (2)' }))

    const negroniNote = screen.getByLabelText('Note for Negroni (optional)') as HTMLInputElement
    const margaritaNote = screen.getByLabelText(
      'Note for Margarita (optional)',
    ) as HTMLInputElement
    expect(negroniNote.maxLength).toBe(200)
    expect(margaritaNote.maxLength).toBe(200)

    fireEvent.change(negroniNote, { target: { value: '  no ice  ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Increase Negroni' }))
    expect(
      (screen.getByLabelText('Note for Negroni (optional)') as HTMLInputElement).value,
    ).toBe('  no ice  ')
    fireEvent.click(screen.getByRole('button', { name: 'Decrease Negroni' }))
    expect(
      (screen.getByLabelText('Note for Negroni (optional)') as HTMLInputElement).value,
    ).toBe('  no ice  ')

    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    await screen.findByRole('status', { name: 'Order confirmation' })
    expect(bodies).toHaveLength(1)
    expect(bodies[0].items).toEqual([
      { drink_id: 'drink-negroni', quantity: 1, note: 'no ice' },
      { drink_id: 'drink-margarita', quantity: 1, note: '' },
    ])

    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (1)' }))
    expect(
      (screen.getByLabelText('Note for Negroni (optional)') as HTMLInputElement).value,
    ).toBe('')
  })

  it('opens cart with focus inside the dialog, traps Tab, closes on Escape, and restores focus to Cart', async () => {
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

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    const cartButton = screen.getByRole('button', { name: 'Cart (1)' })
    cartButton.focus()
    fireEvent.click(cartButton)

    const dialog = screen.getByRole('dialog', { name: 'Your cart' })
    const close = screen.getByRole('button', { name: 'Close' })
    expect(document.activeElement).toBe(close)

    const placeOrder = screen.getByRole('button', { name: 'Place order' })
    placeOrder.focus()
    fireEvent.keyDown(placeOrder, { key: 'Tab' })
    expect(document.activeElement).toBe(close)

    close.focus()
    fireEvent.keyDown(close, { key: 'Tab', shiftKey: true })
    expect(document.activeElement).toBe(placeOrder)

    fireEvent.keyDown(dialog, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.activeElement).toBe(cartButton)
  })

  it('restores focus to Cart when opened by pointer without focusing the trigger', async () => {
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

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    const cartButton = screen.getByRole('button', { name: 'Cart (1)' })
    // No cartButton.focus(): jsdom click does not focus, mirroring WebKit/Safari taps.
    fireEvent.click(cartButton)

    const dialog = screen.getByRole('dialog', { name: 'Your cart' })
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Close' }))

    fireEvent.keyDown(dialog, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.activeElement).toBe(cartButton)
  })

  it('retries the menu load after a network error', async () => {
    const mockFetch = vi
      .fn()
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValue({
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

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Could not load menu' }),
    ).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    expect(
      await screen.findByRole('heading', { level: 1, name: 'The Home Bar' }),
    ).toBeTruthy()
    const menuCalls = mockFetch.mock.calls.filter(([url]) => url === '/api/bars/demo-bar')
    expect(menuCalls).toHaveLength(2)
  })

  it('keeps the Retry button when the menu retry fails again', async () => {
    const mockFetch = vi.fn().mockRejectedValue(new Error('network down'))
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Could not load menu' }),
    ).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    await waitFor(() => {
      expect(mockFetch).toHaveBeenCalledTimes(2)
    })

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Could not load menu' }),
    ).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Retry' })).toBeTruthy()
  })

  it('closing the cart after placing an order does not throw or focus a disabled control', async () => {
    const mockFetch = vi.fn().mockImplementation((url: string) => {
      if (url === '/api/bars/demo-bar') {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => menuPayload,
        })
      }
      if (url === '/api/bars/demo-bar/orders') {
        return Promise.resolve({
          ok: true,
          status: 201,
          json: async () => ({ id: 'order-1', status: 'pending', total_cents: 1200 }),
        })
      }
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    const cartButton = screen.getByRole('button', { name: 'Cart (1)' })
    cartButton.focus()
    fireEvent.click(cartButton)
    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    await screen.findByRole('status', { name: 'Order confirmation' })
    expect(screen.queryByRole('dialog')).toBeNull()
    const disabledCart = screen.getByRole('button', { name: 'Cart' }) as HTMLButtonElement
    expect(disabledCart.disabled).toBe(true)
    expect(document.activeElement).not.toBe(disabledCart)
  })

  it('shows the payment status on the confirmation card when payments are enabled', async () => {
    const mockFetch = vi.fn().mockImplementation((url: string) => {
      if (url === '/api/bars/demo-bar') {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => ({
            ...menuPayload,
            bar: { ...menuPayload.bar, payments_enabled: true },
          }),
        })
      }
      if (url === '/api/bars/demo-bar/orders') {
        return Promise.resolve({
          ok: true,
          status: 201,
          json: async () => ({
            id: 'order-1',
            status: 'pending',
            total_cents: 1200,
            payment_status: 'unpaid',
          }),
        })
      }
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (1)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    const status = await screen.findByRole('status', { name: 'Order confirmation' })
    const payment = status.querySelector('.order-success-payment')
    expect(payment?.textContent).toBe('Payment: Unpaid')
  })

  it('hides the payment status on the confirmation card when payments are disabled', async () => {
    const mockFetch = vi.fn().mockImplementation((url: string) => {
      if (url === '/api/bars/demo-bar') {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => menuPayload,
        })
      }
      if (url === '/api/bars/demo-bar/orders') {
        return Promise.resolve({
          ok: true,
          status: 201,
          json: async () => ({
            id: 'order-1',
            status: 'pending',
            total_cents: 1200,
            payment_status: 'unpaid',
          }),
        })
      }
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (1)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    const status = await screen.findByRole('status', { name: 'Order confirmation' })
    expect(status.querySelector('.order-success-payment')).toBeNull()
    expect(status.textContent).not.toContain('Payment:')
  })

  it('shows a complete recovery sentence when the bar is not found', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: false,
      status: 404,
      json: async () => ({ detail: 'Bar not found' }),
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="does-not-exist" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'Restaurant not found' })
    const link = screen.getByRole('link', { name: 'Back to Opentap' })
    expect(link.getAttribute('href')).toBe('/')
    expect(link.closest('p')?.textContent).toBe(
      "We couldn't find a restaurant at this link. Check the link for typos, or use Back to Opentap.",
    )
  })

  it('offers an inline retry form on not found', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: false,
      status: 404,
      json: async () => ({ detail: 'Bar not found' }),
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="does-not-exist" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'Restaurant not found' })
    const input = screen.getByLabelText('Restaurant link or slug') as HTMLInputElement
    expect(input.value).toBe('/b/does-not-exist')
    expect(screen.getByRole('button', { name: 'Open menu' })).toBeTruthy()
  })

  it('names unavailable drinks, removes those cart lines, and refreshes the menu on a 409', async () => {
    let menuCalls = 0
    const refreshedMenu = {
      ...menuPayload,
      drinks: menuPayload.drinks.map((drink) =>
        drink.id === 'drink-negroni' ? { ...drink, is_available: false } : drink,
      ),
    }
    const mockFetch = vi.fn().mockImplementation((url: string) => {
      if (url === '/api/bars/demo-bar') {
        menuCalls += 1
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => (menuCalls === 1 ? menuPayload : refreshedMenu),
        })
      }
      if (url === '/api/bars/demo-bar/orders') {
        return Promise.resolve({
          ok: false,
          status: 409,
          json: async () => ({
            detail: 'Negroni is not available',
            unavailable_drink_ids: ['drink-negroni'],
          }),
        })
      }
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    fireEvent.click(screen.getByRole('button', { name: 'Add Margarita' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (2)' }))
    fireEvent.change(screen.getByLabelText('Note for Margarita (optional)'), {
      target: { value: 'salt rim' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe('Negroni is not available. Removed from cart.')
    const dialog = screen.getByRole('dialog', { name: 'Your cart' })
    expect(within(dialog).getByText('Margarita')).toBeTruthy()
    expect(within(dialog).queryByLabelText('Note for Negroni (optional)')).toBeNull()
    expect(
      (within(dialog).getByLabelText('Note for Margarita (optional)') as HTMLInputElement)
        .value,
    ).toBe('salt rim')
    expect(dialog.querySelector('.cart-total')?.textContent).toBe('$11.00')

    await waitFor(() => {
      expect(menuCalls).toBe(2)
    })
    const negroniRow = screen
      .getAllByText('Negroni')
      .map((node) => node.closest('li'))
      .find((row) => row?.classList.contains('drink'))
    expect(negroniRow?.textContent).toContain('Sold out')
    expect(screen.queryByRole('button', { name: 'Add Negroni' })).toBeNull()
  })

  it('keeps the cart unchanged when a 409 has no unavailable ids', async () => {
    let menuCalls = 0
    const mockFetch = vi.fn().mockImplementation((url: string) => {
      if (url === '/api/bars/demo-bar') {
        menuCalls += 1
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => menuPayload,
        })
      }
      if (url === '/api/bars/demo-bar/orders') {
        return Promise.resolve({
          ok: false,
          status: 409,
          json: async () => ({ detail: 'Drink is not available' }),
        })
      }
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    fireEvent.click(screen.getByRole('button', { name: 'Add Margarita' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (2)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    expect((await screen.findByRole('alert')).textContent).toBe('Drink is not available')
    const dialog = screen.getByRole('dialog', { name: 'Your cart' })
    expect(within(dialog).getByText('Negroni')).toBeTruthy()
    expect(within(dialog).getByText('Margarita')).toBeTruthy()
    expect(menuCalls).toBe(1)
    expect(
      (screen.getByRole('button', { name: 'Place order' }) as HTMLButtonElement).disabled,
    ).toBe(false)
  })

  it('disables Place order when a conflict removes every cart line', async () => {
    const mockFetch = vi.fn().mockImplementation((url: string) => {
      if (url === '/api/bars/demo-bar') {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => menuPayload,
        })
      }
      if (url === '/api/bars/demo-bar/orders') {
        return Promise.resolve({
          ok: false,
          status: 409,
          json: async () => ({
            detail: 'Negroni is not available',
            unavailable_drink_ids: ['drink-negroni'],
          }),
        })
      }
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (1)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    expect((await screen.findByRole('alert')).textContent).toBe(
      'Negroni is not available. Removed from cart.',
    )
    expect(screen.getByRole('dialog', { name: 'Your cart' })).toBeTruthy()
    expect(
      (screen.getByRole('button', { name: 'Place order' }) as HTMLButtonElement).disabled,
    ).toBe(true)
  })

  it('has a persistent empty cart live region with polite atomic announcements', async () => {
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

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    const live = screen.getByRole('status', { name: 'Cart updates' })
    expect(live.classList.contains('cart-live-region')).toBe(true)
    expect(live.getAttribute('aria-live')).toBe('polite')
    expect(live.getAttribute('aria-atomic')).toBe('true')
    expect(live.textContent).toBe('')

    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (1)' }))
    expect(screen.getByRole('dialog', { name: 'Your cart' })).toBeTruthy()
    expect(screen.getByRole('status', { name: 'Cart updates' })).toBe(live)
    expect(live.textContent).toBe('Negroni added. Cart: 1 item, $12.00.')
  })

  it('announces added drinks with total cart item count and formatted total', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => menuPayload,
    })
    vi.stubGlobal('fetch', mockFetch)

    const { unmount } = render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    const live = screen.getByRole('status', { name: 'Cart updates' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    expect(live.textContent).toBe('Negroni added. Cart: 1 item, $12.00.')
    fireEvent.click(screen.getByRole('button', { name: 'Add Margarita' }))
    expect(live.textContent).toBe('Margarita added. Cart: 2 items, $23.00.')

    unmount()
    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )
    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Sparkling Water' }))
    expect(screen.getByRole('status', { name: 'Cart updates' }).textContent).toBe(
      'Sparkling Water added. Cart: 1 item, Free.',
    )
  })

  it('announces the quantity cap instead of claiming a drink was added again', async () => {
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

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    const live = screen.getByRole('status', { name: 'Cart updates' })
    const addNegroni = screen.getByRole('button', { name: 'Add Negroni' })
    for (let i = 0; i < 99; i += 1) {
      fireEvent.click(addNegroni)
    }
    expect(live.textContent).toBe('Negroni added. Cart: 99 items, $1,188.00.')
    fireEvent.click(addNegroni)
    expect(live.textContent).toBe('Negroni quantity 99. Cart: 99 items, $1,188.00.')
  })

  it('announces stepper quantity changes and removals in the cart', async () => {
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

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    const live = screen.getByRole('status', { name: 'Cart updates' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    fireEvent.click(screen.getByRole('button', { name: 'Add Margarita' }))
    expect(live.textContent).toBe('Margarita added. Cart: 2 items, $23.00.')

    fireEvent.click(screen.getByRole('button', { name: 'Cart (2)' }))
    expect(live.textContent).toBe('Margarita added. Cart: 2 items, $23.00.')
    fireEvent.change(screen.getByLabelText('Note for Negroni (optional)'), {
      target: { value: 'no ice' },
    })
    fireEvent.change(screen.getByLabelText('Name (optional)'), {
      target: { value: 'Riley' },
    })
    fireEvent.change(screen.getByLabelText('Order note (optional)'), {
      target: { value: 'For the patio' },
    })
    expect(live.textContent).toBe('Margarita added. Cart: 2 items, $23.00.')

    fireEvent.click(screen.getByRole('button', { name: 'Increase Negroni' }))
    expect(live.textContent).toBe('Negroni quantity 2. Cart: 3 items, $35.00.')
    fireEvent.click(screen.getByRole('button', { name: 'Decrease Margarita' }))
    expect(live.textContent).toBe('Margarita removed. Cart: 2 items, $24.00.')

    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(live.textContent).toBe('Margarita removed. Cart: 2 items, $24.00.')
    fireEvent.click(screen.getByRole('button', { name: 'Cart (2)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Decrease Negroni' }))
    expect(live.textContent).toBe('Negroni quantity 1. Cart: 1 item, $12.00.')
    fireEvent.click(screen.getByRole('button', { name: 'Decrease Negroni' }))
    expect(live.textContent).toBe('Negroni removed. Cart is empty.')
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('resets cart announcements after an order is placed while keeping the order confirmation status', async () => {
    const mockFetch = vi.fn().mockImplementation((url: string) => {
      if (url === '/api/bars/demo-bar') {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => menuPayload,
        })
      }
      if (url === '/api/bars/demo-bar/orders') {
        return Promise.resolve({
          ok: true,
          status: 201,
          json: async () => ({ id: 'order-1', status: 'pending', total_cents: 1200 }),
        })
      }
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    })
    vi.stubGlobal('fetch', mockFetch)

    render(
      <MemoryRouter>
        <GuestMenu slug="demo-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    const live = screen.getByRole('status', { name: 'Cart updates' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Negroni' }))
    expect(live.textContent).toBe('Negroni added. Cart: 1 item, $12.00.')
    fireEvent.click(screen.getByRole('button', { name: 'Cart (1)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    const confirmation = await screen.findByRole('status', {
      name: 'Order confirmation',
    })
    expect(confirmation.getAttribute('role')).toBe('status')
    expect(confirmation.textContent).toContain('Order placed')
    expect(live.textContent).toBe('')
  })
})

describe('GuestMenu money modes', () => {
  const yenMenuPayload = {
    bar: {
      slug: 'yen-bar',
      name: 'Yen Bar',
      tagline: '',
      currency: 'JPY',
      payments_enabled: false,
      price_exponent_mode: 'minor_units',
    },
    categories: [{ id: 'cat-1', name: 'Drinks', sort_order: 0 }],
    drinks: [
      {
        id: 'drink-sake',
        category_id: 'cat-1',
        name: 'Sake',
        description: '',
        price_cents: 500,
        image_url: null,
        is_available: true,
        sort_order: 0,
      },
      {
        id: 'drink-water',
        category_id: 'cat-1',
        name: 'Water',
        description: '',
        price_cents: 0,
        image_url: null,
        is_available: true,
        sort_order: 1,
      },
    ],
  }

  function installMenuFetch(menu: unknown, order: unknown) {
    const mockFetch = vi.fn().mockImplementation((url: string) => {
      if (url === '/api/bars/yen-bar' || url === '/api/bars/demo-bar') {
        return Promise.resolve({ ok: true, status: 200, json: async () => menu })
      }
      if (url === '/api/bars/yen-bar/orders' || url === '/api/bars/demo-bar/orders') {
        return Promise.resolve({ ok: true, status: 201, json: async () => order })
      }
      return Promise.reject(new Error(`unexpected fetch ${url}`))
    })
    vi.stubGlobal('fetch', mockFetch)
  }

  it('renders JPY minor_units menu, cart, and confirmation', async () => {
    installMenuFetch(yenMenuPayload, {
      id: 'order-1',
      status: 'pending',
      total_cents: 500,
      currency: 'JPY',
      price_exponent_mode: 'minor_units',
    })

    render(
      <MemoryRouter>
        <GuestMenu slug="yen-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'Yen Bar' })
    expect(screen.getByText('Sake').closest('li')?.textContent).toContain('¥500')
    expect(screen.getByText('Water').closest('li')?.textContent).toContain('Free')

    fireEvent.click(screen.getByRole('button', { name: 'Add Sake' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (1)' }))
    expect(screen.getByRole('dialog', { name: 'Your cart' }).textContent).toContain('¥500')
    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    const confirmation = await screen.findByRole('status', { name: 'Order confirmation' })
    expect(confirmation.textContent).toContain('Total: ¥500')
    expect(screen.queryByRole('button', { name: /pay/i })).toBeNull()
  })

  it('uses the order-create response snapshots for confirmation instead of bar values', async () => {
    installMenuFetch(yenMenuPayload, {
      id: 'order-1',
      status: 'pending',
      total_cents: 500,
      currency: 'USD',
      price_exponent_mode: 'legacy_100',
    })

    render(
      <MemoryRouter>
        <GuestMenu slug="yen-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'Yen Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Sake' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (1)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    const confirmation = await screen.findByRole('status', { name: 'Order confirmation' })
    expect(confirmation.textContent).toContain('Total: $5.00')
  })

  it('treats a NULL or missing order snapshot mode as legacy_100, not the bar mode', async () => {
    installMenuFetch(yenMenuPayload, {
      id: 'order-1',
      status: 'pending',
      total_cents: 500,
      currency: 'JPY',
      price_exponent_mode: null,
    })

    render(
      <MemoryRouter>
        <GuestMenu slug="yen-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'Yen Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Sake' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (1)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    const confirmation = await screen.findByRole('status', { name: 'Order confirmation' })
    expect(confirmation.textContent).toContain('Total: ¥5')
  })

  it('treats a missing order snapshot mode field as legacy_100', async () => {
    installMenuFetch(yenMenuPayload, {
      id: 'order-1',
      status: 'pending',
      total_cents: 500,
      currency: 'JPY',
    })

    render(
      <MemoryRouter>
        <GuestMenu slug="yen-bar" />
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { level: 1, name: 'Yen Bar' })
    fireEvent.click(screen.getByRole('button', { name: 'Add Sake' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cart (1)' }))
    fireEvent.click(screen.getByRole('button', { name: 'Place order' }))

    const confirmation = await screen.findByRole('status', { name: 'Order confirmation' })
    expect(confirmation.textContent).toContain('Total: ¥5')
  })
})
