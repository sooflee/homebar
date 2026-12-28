import { StrictMode } from 'react'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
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
      description: '',
      price_cents: 1200,
      image_url: null,
      is_available: true,
      sort_order: 0,
    },
    {
      id: 'drink-margarita',
      category_id: 'cat-classics',
      name: 'Margarita',
      description: '',
      price_cents: 1100,
      image_url: null,
      is_available: true,
      sort_order: 1,
    },
    {
      id: 'drink-old-fashioned',
      category_id: 'cat-classics',
      name: 'Old Fashioned',
      description: '',
      price_cents: 1300,
      image_url: null,
      is_available: true,
      sort_order: 2,
    },
    {
      id: 'drink-house-lager',
      category_id: 'cat-classics',
      name: 'House Lager',
      description: '',
      price_cents: 600,
      image_url: null,
      is_available: false,
      sort_order: 3,
    },
  ],
}

type DetailItem = {
  drink_id: string | null
  drink_name: string
  quantity: number
  unit_price_cents?: number
  note?: string
}

function makeOrderDetail(items: DetailItem[]) {
  return {
    id: 'order-detail',
    guest_name: 'Alex',
    status: 'served',
    payment_status: 'not_required',
    total_cents: 9999,
    note: '',
    created_at: '2026-12-20T22:50:00Z',
    updated_at: '2026-12-20T23:05:00Z',
    items: items.map((item, index) => ({
      id: `item-${index}`,
      drink_id: item.drink_id,
      drink_name: item.drink_name,
      unit_price_cents: item.unit_price_cents ?? 100,
      quantity: item.quantity,
      note: item.note ?? '',
    })),
    status_history: [],
  }
}

function makeOrder(id: string, status: string, drinkName: string) {
  return {
    id,
    guest_name: 'Alex',
    status,
    payment_status: 'not_required',
    total_cents: 1200,
    note: '',
    created_at: '2026-12-20T22:50:00Z',
    updated_at: '2026-12-20T23:05:00Z',
    items: [
      {
        id: `item-${id}`,
        drink_id: 'drink-negroni',
        drink_name: drinkName,
        unit_price_cents: 1200,
        quantity: 1,
        note: '',
      },
    ],
    status_history: [],
  }
}

type FetchOptions = {
  items?: DetailItem[]
  detailStatus?: number
  detailBody?: unknown
  detailThrows?: boolean
  malformedJson?: boolean
  orders?: unknown[]
}

function installFetch(options: FetchOptions = {}) {
  const posts: string[] = []
  const postBodies: Record<string, unknown>[] = []
  const funnelEvents: Record<string, unknown>[] = []
  const mockFetch = vi.fn((url: string, init?: RequestInit) => {
    if (url === '/api/bars/funnel-events') {
      funnelEvents.push(JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>)
      return Promise.resolve({ ok: true, status: 202, json: async () => ({}) })
    }
    if (url === '/api/bars/demo-bar') {
      return Promise.resolve({ ok: true, status: 200, json: async () => menuPayload })
    }
    if (url.startsWith('/api/bars/demo-bar/orders?guest_token=')) {
      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => ({ orders: options.orders ?? [] }),
      })
    }
    if (url === '/api/bars/demo-bar/orders') {
      if (init?.method === 'POST') {
        posts.push(url)
        postBodies.push(JSON.parse(String(init.body ?? '{}')) as Record<string, unknown>)
      }
      return Promise.resolve({
        ok: true,
        status: 201,
        json: async () => ({ id: 'order-new', status: 'pending', total_cents: 0 }),
      })
    }
    if (url.startsWith('/api/bars/demo-bar/orders/')) {
      if (options.detailThrows) {
        return Promise.reject(new Error('network down'))
      }
      if (options.detailStatus && options.detailStatus !== 200) {
        return Promise.resolve({
          ok: false,
          status: options.detailStatus,
          json: async () => ({ detail: 'Order not found' }),
        })
      }
      if (options.malformedJson) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => {
            throw new SyntaxError('bad json')
          },
        })
      }
      if (options.detailBody !== undefined) {
        return Promise.resolve({
          ok: true,
          status: 200,
          json: async () => options.detailBody,
        })
      }
      return Promise.resolve({
        ok: true,
        status: 200,
        json: async () => makeOrderDetail(options.items ?? []),
      })
    }
    return Promise.reject(new Error(`unexpected fetch ${url}`))
  })
  vi.stubGlobal('fetch', mockFetch)
  return { funnelEvents, mockFetch, postBodies, posts }
}

function LocationProbe() {
  const location = useLocation()
  return <div data-testid="location">{location.pathname + location.search}</div>
}

function renderMenu(entry: string) {
  return render(
    <StrictMode>
      <MemoryRouter initialEntries={[entry]}>
        <LocationProbe />
        <Routes>
          <Route path="/b/:slug" element={<GuestMenu slug="demo-bar" />} />
        </Routes>
      </MemoryRouter>
    </StrictMode>,
  )
}

afterEach(() => {
  localStorage.clear()
})

describe('guest reorder', () => {
  it('GuestOrdersPage renders an Order again link per card targeting the menu with the order id', async () => {
    localStorage.setItem('homebar_guest_token', 'secret-token')
    installFetch({
      orders: [
        makeOrder('order-preparing', 'preparing', 'Negroni'),
        makeOrder('order-served', 'served', 'Negroni'),
      ],
    })
    const { container } = render(
      <MemoryRouter initialEntries={['/b/demo-bar/orders']}>
        <Routes>
          <Route path="/b/:slug/orders" element={<GuestOrdersPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { name: 'Your orders' })
    const cards = Array.from(container.querySelectorAll('.order-card')) as HTMLElement[]
    expect(cards).toHaveLength(2)
    const expectedIds = ['order-preparing', 'order-served']
    cards.forEach((card, index) => {
      const link = within(card).getByRole('link', {
        name: /^Order again: Order for Alex \(Negroni × 1\) placed /,
      })
      expect(link.textContent).toBe('Order again')
      const href = link.getAttribute('href') ?? ''
      expect(href).toBe(`/b/demo-bar?reorder=${expectedIds[index]}`)
      expect(href).not.toContain('guest_token')
    })
  })

  it('repeated Order again links have distinct accessible names', async () => {
    localStorage.setItem('homebar_guest_token', 'secret-token')
    const orders = [
      {
        ...makeOrder('order-negroni', 'preparing', 'Negroni'),
        created_at: '2026-12-20T22:50:00Z',
      },
      {
        ...makeOrder('order-margarita', 'preparing', 'Margarita'),
        created_at: '2026-12-20T22:51:00Z',
      },
      {
        ...makeOrder('order-water', 'served', 'Sparkling Water'),
        created_at: '2026-12-20T22:52:00Z',
      },
      {
        ...makeOrder('order-negroni-2', 'preparing', 'Negroni'),
        created_at: '2026-12-20T22:53:00Z',
      },
    ]
    installFetch({ orders })
    render(
      <MemoryRouter initialEntries={['/b/demo-bar/orders']}>
        <Routes>
          <Route path="/b/:slug/orders" element={<GuestOrdersPage />} />
        </Routes>
      </MemoryRouter>,
    )

    await screen.findByRole('heading', { name: 'Your orders' })
    const links = screen.getAllByRole('link', { name: /^Order again: / })
    expect(links).toHaveLength(4)
    const expectedItems = ['Negroni × 1', 'Margarita × 1', 'Sparkling Water × 1', 'Negroni × 1']
    links.forEach((link, index) => {
      expect(link.textContent).toBe('Order again')
      expect(link.getAttribute('aria-label')).toMatch(
        new RegExp(`^Order again: Order for Alex \\(${expectedItems[index]}\\) placed `),
      )
      expect(link.getAttribute('href')).toBe(`/b/demo-bar?reorder=${orders[index].id}`)
    })
    const labels = links.map((link) => link.getAttribute('aria-label'))
    expect(new Set(labels).size).toBe(4)
    // Identical item sets are disambiguated by the placed timestamp in the aria-label.
    const negroniLabels = labels.filter((label) => label?.includes('(Negroni × 1)'))
    expect(negroniLabels).toHaveLength(2)
    expect(negroniLabels[0]).not.toBe(negroniLabels[1])
  })

  it('GuestMenu prefills the cart from the reorder param and opens it without submitting', async () => {
    localStorage.setItem('homebar_guest_token', 'secret-token')
    const detailUrl =
      '/api/bars/demo-bar/orders/order-dup?guest_token=secret-token'
    const { funnelEvents, mockFetch, posts } = installFetch({
      items: [
        { drink_id: 'drink-negroni', drink_name: 'Negroni', quantity: 1 },
        { drink_id: 'drink-negroni', drink_name: 'Negroni', quantity: 1 },
      ],
    })
    renderMenu('/b/demo-bar?reorder=order-dup')

    const dialog = await screen.findByRole('dialog', { name: 'Your cart' })
    expect(mockFetch).toHaveBeenCalledWith(detailUrl)
    expect(dialog.querySelectorAll('.cart-line')).toHaveLength(1)
    expect(dialog.querySelector('.cart-line-name')?.textContent).toBe('Negroni')
    expect(dialog.querySelector('.cart-qty')?.textContent).toBe('2')
    // Current menu price ($12.00 x 2) wins over the historical unit_price_cents.
    expect(dialog.querySelector('.cart-total')?.textContent).toBe('$24.00')
    expect(screen.getByRole('button', { name: 'Cart (2)' })).toBeTruthy()
    expect(posts).toEqual([])
    await waitFor(() => {
      expect(screen.getByTestId('location').textContent).toBe('/b/demo-bar')
    })
    await waitFor(() => {
      expect(funnelEvents.filter((event) => event.event === 'cart_opened')).toEqual([
        { event: 'cart_opened', bar_slug: 'demo-bar' },
      ])
    })
  })

  it('GuestMenu preserves prior item notes when reordering and merges duplicates', async () => {
    localStorage.setItem('homebar_guest_token', 'secret-token')
    const longNote = `  ${'n'.repeat(205)}  `
    const { postBodies, posts } = installFetch({
      items: [
        { drink_id: 'drink-negroni', drink_name: 'Negroni', quantity: 1, note: 'extra orange' },
        { drink_id: 'drink-negroni', drink_name: 'Negroni', quantity: 1, note: 'no ice' },
        {
          drink_id: 'drink-margarita',
          drink_name: 'Margarita',
          quantity: 1,
          note: longNote,
        },
      ],
    })
    renderMenu('/b/demo-bar?reorder=order-notes')

    const dialog = await screen.findByRole('dialog', { name: 'Your cart' })
    const negroniNote = within(dialog).getByLabelText(
      'Note for Negroni (optional)',
    ) as HTMLInputElement
    expect(negroniNote.value).toBe('extra orange')
    const margaritaNote = within(dialog).getByLabelText(
      'Note for Margarita (optional)',
    ) as HTMLInputElement
    expect(margaritaNote.value.length).toBe(200)
    expect(posts).toEqual([])

    fireEvent.click(within(dialog).getByRole('button', { name: 'Place order' }))

    await screen.findByRole('status', { name: 'Order confirmation' })
    expect(postBodies).toHaveLength(1)
    expect(postBodies[0].items).toEqual([
      { drink_id: 'drink-negroni', quantity: 2, note: 'extra orange' },
      {
        drink_id: 'drink-margarita',
        quantity: 1,
        note: `  ${'n'.repeat(198)}`.trim(),
      },
    ])
  })

  it('GuestMenu skips unavailable and missing drinks and reports them', async () => {
    localStorage.setItem('homebar_guest_token', 'secret-token')
    const { posts } = installFetch({
      items: [
        { drink_id: 'drink-negroni', drink_name: 'Negroni', quantity: 1 },
        {
          drink_id: 'drink-house-lager',
          drink_name: 'Old Lager Name',
          quantity: 2,
        },
        { drink_id: 'drink-gone', drink_name: 'Gone Drink', quantity: 1 },
        { drink_id: null, drink_name: 'Mystery Shot', quantity: 1 },
      ],
    })
    renderMenu('/b/demo-bar?reorder=order-mixed')

    const dialog = await screen.findByRole('dialog', { name: 'Your cart' })
    expect(dialog.querySelectorAll('.cart-line')).toHaveLength(1)
    expect(dialog.querySelector('.cart-line-name')?.textContent).toBe('Negroni')
    expect(dialog.querySelector('.cart-total')?.textContent).toBe('$12.00')
    expect(within(dialog).getByRole('status').textContent).toBe(
      'Unavailable items skipped: House Lager, Gone Drink, Mystery Shot',
    )
    expect(screen.getByRole('button', { name: 'Cart (1)' })).toBeTruthy()
    expect(posts).toEqual([])
  })

  it('GuestMenu reports when every item is unavailable and keeps the cart closed', async () => {
    localStorage.setItem('homebar_guest_token', 'secret-token')
    installFetch({
      items: [
        { drink_id: 'drink-house-lager', drink_name: 'House Lager', quantity: 1 },
        { drink_id: 'drink-gone', drink_name: 'Gone Drink', quantity: 1 },
      ],
    })
    renderMenu('/b/demo-bar?reorder=order-unavailable')

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    const notice = await waitFor(() => {
      const element = document.querySelector('.reorder-notice')
      expect(element).toBeTruthy()
      return element as HTMLElement
    })
    expect(notice.getAttribute('role')).toBe('status')
    expect(notice.textContent).toBe('Unavailable items skipped: House Lager, Gone Drink')
    expect(screen.queryByRole('dialog')).toBeNull()
    const cartButton = screen.getByRole('button', { name: 'Cart' }) as HTMLButtonElement
    expect(cartButton.disabled).toBe(true)
    await waitFor(() => {
      expect(screen.getByTestId('location').textContent).toBe('/b/demo-bar')
    })
  })

  it('GuestMenu handles an unknown or non-owned reorder id gracefully', async () => {
    localStorage.setItem('homebar_guest_token', 'secret-token')
    const { posts } = installFetch({ detailStatus: 404 })
    renderMenu('/b/demo-bar?reorder=not-my-order')

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    const notice = await waitFor(() => {
      const element = document.querySelector('.reorder-notice')
      expect(element).toBeTruthy()
      return element as HTMLElement
    })
    expect(notice.getAttribute('role')).toBe('status')
    expect(notice.textContent).toBe('Could not load that order.')
    expect(screen.queryByRole('dialog')).toBeNull()
    const cartButton = screen.getByRole('button', { name: 'Cart' }) as HTMLButtonElement
    expect(cartButton.disabled).toBe(true)
    expect(posts).toEqual([])
    await waitFor(() => {
      expect(screen.getByTestId('location').textContent).toBe('/b/demo-bar')
    })
  })

  it('GuestMenu treats a malformed reorder response as a failed lookup', async () => {
    localStorage.setItem('homebar_guest_token', 'secret-token')
    installFetch({ detailBody: { id: 'order-bad', items: 'nope' } })
    renderMenu('/b/demo-bar?reorder=order-bad')

    await screen.findByRole('heading', { level: 1, name: 'The Home Bar' })
    const notice = await waitFor(() => {
      const element = document.querySelector('.reorder-notice')
      expect(element).toBeTruthy()
      return element as HTMLElement
    })
    expect(notice.getAttribute('role')).toBe('status')
    expect(notice.textContent).toBe('Could not load that order.')
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})
