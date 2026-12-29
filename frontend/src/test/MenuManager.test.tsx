import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import MenuManager from '../MenuManager'

type MePayload = {
  bar: { name: string; currency: string; price_exponent_mode?: string | null }
  role?: string
}

type CategoryFixture = { id: string; name: string; sort_order: number }

type DrinkFixture = {
  id: string
  category_id: string | null
  name: string
  description: string
  price_cents: number
  image_url: string | null
  is_available: boolean
  sort_order: number
  kind?: 'food' | 'drink'
}

type Call = { url: string; method: string; body?: unknown }

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  }
}

function installFetch(
  me: MePayload,
  options: {
    meStatus?: number
    signOutRejects?: boolean
    categories?: CategoryFixture[]
    drinks?: DrinkFixture[]
  } = {},
) {
  const calls: Call[] = []
  const mockFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = (init?.method ?? 'GET').toUpperCase()
    const body =
      typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined
    calls.push(body === undefined ? { url, method } : { url, method, body })
    if (url === '/api/staff/me') return jsonResponse(me, options.meStatus ?? 200)
    if (url === '/api/staff/menu/categories') {
      return jsonResponse({ categories: options.categories ?? [] })
    }
    if (url === '/api/staff/menu/drinks' && method === 'POST') {
      const payload = body as {
        name?: string
        category_id?: string | null
        description?: string
        price_cents?: number
        image_url?: string | null
        is_available?: boolean
        sort_order?: number
        kind?: 'food' | 'drink'
      }
      return jsonResponse(
        {
          drink: {
            id: 'd-created',
            category_id: payload.category_id ?? null,
            name: payload.name ?? 'New drink',
            description: payload.description ?? '',
            price_cents: payload.price_cents ?? 0,
            image_url: payload.image_url ?? null,
            is_available: payload.is_available ?? true,
            sort_order: payload.sort_order ?? 0,
            kind: payload.kind ?? 'drink',
          },
        },
        201,
      )
    }
    if (url.startsWith('/api/staff/menu/drinks/') && method === 'PATCH') {
      return jsonResponse({ drink: { id: url.split('/').pop() } })
    }
    if (url === '/api/staff/menu/drinks') {
      return jsonResponse({ drinks: options.drinks ?? [] })
    }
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

  it('shows a Back to admin link for admin sessions', async () => {
    installFetch({ bar: { name: 'Admin Bar', currency: 'USD' }, role: 'admin' })
    renderPage()

    await screen.findByRole('heading', { name: 'Menu manager' })
    const adminLink = screen.getByRole('link', { name: 'Back to admin' })
    expect(adminLink.getAttribute('href')).toBe('/admin')
    const nav = screen.getByRole('navigation', { name: 'Staff navigation' })
    expect(nav.contains(adminLink)).toBe(true)
    expect(screen.getByRole('link', { name: 'Order queue' })).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Sign out' })).toBeTruthy()
  })

  it('does not show Back to admin for a staff session', async () => {
    installFetch({ bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' })
    renderPage()

    await screen.findByRole('heading', { name: 'Menu manager' })
    expect(screen.queryByRole('link', { name: 'Back to admin' })).toBeNull()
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

describe('MenuManager signed-out guard', () => {
  afterEach(() => {
    document.title = 'Opentap'
  })

  it('shows both staff and host sign-in links when signed out', async () => {
    installFetch({ bar: { name: 'The Home Bar', currency: 'USD' } }, { meStatus: 401 })
    renderPage()

    expect(
      await screen.findByRole('heading', { level: 1, name: 'Staff sign in required' }),
    ).toBeTruthy()
    expect(screen.queryByRole('heading', { name: 'Menu manager' })).toBeNull()
    expect(document.title).toBe('Staff sign in required — Opentap')
    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe('Sign in as staff or admin to continue.')
    const staffLink = screen.getByRole('link', { name: 'Staff sign in' })
    expect(staffLink.getAttribute('href')).toBe('/staff')
    const hostLink = screen.getByRole('link', { name: 'Host log in' })
    expect(hostLink.getAttribute('href')).toBe('/login')

    fireEvent.click(hostLink)
    await screen.findByRole('heading', { name: 'Log in' })
  })
})

describe('MenuManager repeated row action names', () => {
  it('repeated row actions have target-specific accessible names', async () => {
    const categories: CategoryFixture[] = [
      { id: 'cat-classics', name: 'Classics', sort_order: 0 },
      { id: 'cat-beer', name: 'Beer & Wine', sort_order: 1 },
    ]
    const drinks: DrinkFixture[] = [
      {
        id: 'd-negroni',
        category_id: 'cat-classics',
        name: 'Negroni',
        description: '',
        price_cents: 1200,
        image_url: null,
        is_available: true,
        sort_order: 0,
      },
      {
        id: 'd-lager',
        category_id: 'cat-beer',
        name: 'House Lager',
        description: '',
        price_cents: 600,
        image_url: null,
        is_available: false,
        sort_order: 0,
      },
    ]
    installFetch(
      { bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' },
      { categories, drinks },
    )
    renderPage()

    const categoriesSection = (
      await screen.findByRole('heading', { name: 'Categories' })
    ).closest('section') as HTMLElement
    const drinksSection = (
      await screen.findByRole('heading', { name: 'Menu items' })
    ).closest('section') as HTMLElement
    await within(drinksSection).findAllByRole('heading', { level: 3 })

    const editCategory = within(categoriesSection).getByRole('button', {
      name: 'Edit category Classics',
    })
    expect(editCategory.textContent).toBe('Edit')
    const deleteCategory = within(categoriesSection).getByRole('button', {
      name: 'Delete category Beer & Wine',
    })
    expect(deleteCategory.textContent).toBe('Delete')
    const deleteCategoryClassics = within(categoriesSection).getByRole('button', {
      name: 'Delete category Classics',
    })
    expect(deleteCategoryClassics.textContent).toBe('Delete')

    const markSoldOut = within(drinksSection).getByRole('button', {
      name: 'Mark sold out Negroni',
    })
    expect(markSoldOut.textContent).toBe('Mark sold out')
    const markAvailable = within(drinksSection).getByRole('button', {
      name: 'Mark available House Lager',
    })
    expect(markAvailable.textContent).toBe('Mark available')
    const editDrink = within(drinksSection).getByRole('button', { name: 'Edit item Negroni' })
    expect(editDrink.textContent).toBe('Edit')
    const deleteDrink = within(drinksSection).getByRole('button', {
      name: 'Delete item Negroni',
    })
    expect(deleteDrink.textContent).toBe('Delete')

    const categoryLabels = Array.from(
      categoriesSection.querySelectorAll('.item-actions button'),
    ).map((button) => button.getAttribute('aria-label'))
    expect(categoryLabels).toHaveLength(categories.length * 2)
    expect(categoryLabels.every((label) => typeof label === 'string' && label.length > 0)).toBe(
      true,
    )
    expect(new Set(categoryLabels).size).toBe(categoryLabels.length)
    const drinkLabels = Array.from(drinksSection.querySelectorAll('.item-actions button')).map(
      (button) => button.getAttribute('aria-label'),
    )
    expect(drinkLabels.every((label) => typeof label === 'string' && label.length > 0)).toBe(true)
    expect(new Set(drinkLabels).size).toBe(drinkLabels.length)
  })
})

describe('MenuManager new drink default category', () => {
  const categories: CategoryFixture[] = [
    { id: 'cat-zero', name: 'Zero Proof', sort_order: 2 },
    { id: 'cat-classics', name: 'Classics', sort_order: 0 },
    { id: 'cat-beer', name: 'Beer & Wine', sort_order: 1 },
  ]

  function assignedDrink(
    id: string,
    name: string,
    categoryId: string | null,
  ): DrinkFixture {
    return {
      id,
      category_id: categoryId,
      name,
      description: '',
      price_cents: 1000,
      image_url: null,
      is_available: true,
      sort_order: 0,
    }
  }

  it('defaults the new-drink category to the first category by sort order', async () => {
    installFetch(
      { bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' },
      { categories },
    )
    renderPage()

    await screen.findByRole('heading', { name: 'Menu items' })
    expect((screen.getByLabelText('Category') as HTMLSelectElement).value).toBe('cat-classics')
  })

  it('creates a drink in the default category without changing the select', async () => {
    const { calls } = installFetch(
      { bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' },
      { categories },
    )
    renderPage()

    await screen.findByRole('heading', { name: 'Menu items' })
    fireEvent.change(screen.getByLabelText('Item name'), { target: { value: 'Negroni' } })
    fireEvent.change(screen.getByLabelText('Price'), { target: { value: '12' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add item' }))

    await waitFor(() => {
      expect(calls).toContainEqual({
        url: '/api/staff/menu/drinks',
        method: 'POST',
        body: expect.objectContaining({ name: 'Negroni', category_id: 'cat-classics' }),
      })
    })
    // After submitting, the form resets to the default category rather than Uncategorized.
    expect((screen.getByLabelText('Category') as HTMLSelectElement).value).toBe('cat-classics')
  })

  it('keeps Uncategorized with an explanation when no categories exist', async () => {
    const { calls } = installFetch(
      { bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' },
      { categories: [] },
    )
    renderPage()

    await screen.findByRole('heading', { name: 'Menu items' })
    const select = screen.getByLabelText('Category')
    expect((select as HTMLSelectElement).value).toBe('')
    expect(select.getAttribute('aria-describedby')).toBe('drink-category-hint')
    expect(
      screen.getByText(
        'Add a category above to group new menu items; until then new items are saved as Uncategorized.',
      ),
    ).toBeTruthy()

    fireEvent.change(screen.getByLabelText('Item name'), { target: { value: 'Mystery Punch' } })
    fireEvent.change(screen.getByLabelText('Price'), { target: { value: '5' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add item' }))

    await waitFor(() => {
      expect(calls).toContainEqual({
        url: '/api/staff/menu/drinks',
        method: 'POST',
        body: expect.objectContaining({ category_id: null }),
      })
    })
  })

  it('preserves an explicit Uncategorized choice when categories exist', async () => {
    const { calls } = installFetch(
      { bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' },
      { categories },
    )
    renderPage()

    await screen.findByRole('heading', { name: 'Menu items' })
    const select = screen.getByLabelText('Category')
    expect((select as HTMLSelectElement).value).toBe('cat-classics')
    fireEvent.change(select, { target: { value: '' } })
    expect((select as HTMLSelectElement).value).toBe('')
    expect(screen.queryByText(/until then new items are saved as Uncategorized/)).toBeNull()

    fireEvent.change(screen.getByLabelText('Item name'), { target: { value: 'Mystery Punch' } })
    fireEvent.change(screen.getByLabelText('Price'), { target: { value: '5' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add item' }))

    await waitFor(() => {
      expect(calls).toContainEqual({
        url: '/api/staff/menu/drinks',
        method: 'POST',
        body: expect.objectContaining({ name: 'Mystery Punch', category_id: null }),
      })
    })
  })

  it('shows Uncategorized when editing an uncategorized drink', async () => {
    installFetch(
      { bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' },
      {
        categories,
        drinks: [assignedDrink('d-mystery', 'Mystery Punch', null)],
      },
    )
    renderPage()

    await screen.findByRole('heading', { name: 'Menu items' })
    expect((screen.getByLabelText('Category') as HTMLSelectElement).value).toBe('cat-classics')
    fireEvent.click(screen.getByRole('button', { name: 'Edit item Mystery Punch' }))
    expect((screen.getByLabelText('Category') as HTMLSelectElement).value).toBe('')
  })
})

describe('MenuManager drinks grouping', () => {
  it('groups drinks by category order and drink sort order with uncategorized last', async () => {
    function drink(
      id: string,
      name: string,
      categoryId: string | null,
      sortOrder: number,
    ): DrinkFixture {
      return {
        id,
        category_id: categoryId,
        name,
        description: '',
        price_cents: 1000,
        image_url: null,
        is_available: true,
        sort_order: sortOrder,
      }
    }

    const categories: CategoryFixture[] = [
      { id: 'cat-zero', name: 'Zero Proof', sort_order: 2 },
      { id: 'cat-beer', name: 'Beer & Wine', sort_order: 1 },
      { id: 'cat-empty', name: 'Empty', sort_order: 3 },
      { id: 'cat-classics', name: 'Classics', sort_order: 0 },
      { id: 'cat-late', name: 'Late Night', sort_order: 5 },
      { id: 'cat-dessert', name: 'Desserts', sort_order: 5 },
    ]
    // Flat API order: global sort_order, then name/id, interleaving categories.
    const drinks: DrinkFixture[] = [
      drink('d-lager', 'House Lager', 'cat-beer', 0),
      drink('d-negroni', 'Negroni', 'cat-classics', 0),
      drink('d-sparkling', 'Sparkling Water', 'cat-zero', 0),
      drink('d-mystery', 'Mystery Punch', null, 0),
      drink('d-margarita', 'Margarita', 'cat-classics', 1),
      drink('d-red-wine', 'Red Wine', 'cat-beer', 1),
      drink('d-old-fashioned', 'Old Fashioned', 'cat-classics', 2),
      drink('d-ghost', 'Ghost Drink', 'cat-deleted', 0),
      drink('d-espresso', 'Espresso Martini', 'cat-late', 0),
      drink('d-affogato', 'Affogato', 'cat-dessert', 0),
    ]
    installFetch(
      { bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' },
      { categories, drinks },
    )
    renderPage()

    const drinksSection = (
      await screen.findByRole('heading', { name: 'Menu items' })
    ).closest('section') as HTMLElement
    await within(drinksSection).findAllByRole('heading', { level: 3 })

    expect(
      screen.getAllByRole('heading', { level: 3 }).map((heading) => heading.textContent),
    ).toEqual([
      'Classics',
      'Beer & Wine',
      'Zero Proof',
      'Late Night',
      'Desserts',
      'Uncategorized',
    ])
    expect(screen.queryByRole('heading', { name: 'Empty', level: 3 })).toBeNull()
    expect(
      within(drinksSection)
        .getAllByRole('listitem')
        .map((item) => item.querySelector('strong')?.textContent),
    ).toEqual([
      'Negroni',
      'Margarita',
      'Old Fashioned',
      'House Lager',
      'Red Wine',
      'Sparkling Water',
      'Espresso Martini',
      'Affogato',
      'Mystery Punch',
      'Ghost Drink',
    ])
  })
})

describe('MenuManager item kind', () => {
  const categories: CategoryFixture[] = [
    { id: 'cat-kitchen', name: 'Kitchen', sort_order: 0 },
  ]

  it('defaults new items to drink and submits Food kind', async () => {
    const { calls } = installFetch(
      { bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' },
      { categories },
    )
    renderPage()

    await screen.findByRole('heading', { name: 'Menu items' })
    const kindSelect = screen.getByLabelText('Kind') as HTMLSelectElement
    expect(kindSelect.value).toBe('drink')
    fireEvent.change(screen.getByLabelText('Item name'), { target: { value: 'Truffle Fries' } })
    fireEvent.change(kindSelect, { target: { value: 'food' } })
    fireEvent.change(screen.getByLabelText('Price'), { target: { value: '8' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add item' }))

    await waitFor(() => {
      expect(calls).toContainEqual({
        url: '/api/staff/menu/drinks',
        method: 'POST',
        body: expect.objectContaining({ name: 'Truffle Fries', kind: 'food' }),
      })
    })
  })

  it('shows kind labels and hydrates the kind when editing', async () => {
    const drinks: DrinkFixture[] = [
      {
        id: 'd-fries',
        category_id: 'cat-kitchen',
        name: 'Truffle Fries',
        description: '',
        price_cents: 800,
        image_url: null,
        is_available: true,
        sort_order: 0,
        kind: 'food',
      },
      {
        id: 'd-soda',
        category_id: 'cat-kitchen',
        name: 'House Soda',
        description: '',
        price_cents: 300,
        image_url: null,
        is_available: true,
        sort_order: 1,
        kind: 'drink',
      },
    ]
    installFetch(
      { bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' },
      { categories, drinks },
    )
    renderPage()

    const itemsSection = (
      await screen.findByRole('heading', { name: 'Menu items' })
    ).closest('section') as HTMLElement
    expect(within(itemsSection).getByText('Truffle Fries').closest('li')?.textContent).toContain(
      'Food',
    )
    expect(within(itemsSection).getByText('House Soda').closest('li')?.textContent).toContain(
      'Drink',
    )
    fireEvent.click(within(itemsSection).getByRole('button', { name: 'Edit item Truffle Fries' }))
    expect((screen.getByLabelText('Kind') as HTMLSelectElement).value).toBe('food')
  })
})

describe('MenuManager money modes', () => {
  const yenDrinks: DrinkFixture[] = [
    {
      id: 'd-sake',
      category_id: null,
      name: 'Sake',
      description: '',
      price_cents: 500,
      image_url: null,
      is_available: true,
      sort_order: 0,
    },
  ]

  it('displays, hydrates, and saves JPY minor_units prices without multiplying by 100', async () => {
    const { calls } = installFetch(
      {
        bar: { name: 'Yen Bar', currency: 'JPY', price_exponent_mode: 'minor_units' },
        role: 'bartender',
      },
      { drinks: yenDrinks },
    )
    renderPage()

    await screen.findByRole('heading', { name: 'Menu items' })
    const sake = screen.getByText('Sake').closest('li')
    expect(sake?.textContent).toContain('¥500')

    fireEvent.click(screen.getByRole('button', { name: 'Edit item Sake' }))
    const priceInput = screen.getByLabelText('Price') as HTMLInputElement
    expect(priceInput.value).toBe('500')
    expect(priceInput.step).toBe('1')
    fireEvent.change(priceInput, { target: { value: '650' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save item' }))

    await waitFor(() => {
      expect(calls).toContainEqual({
        url: '/api/staff/menu/drinks/d-sake',
        method: 'PATCH',
        body: expect.objectContaining({ price_cents: 650 }),
      })
    })

    fireEvent.change(screen.getByLabelText('Item name'), { target: { value: 'Tea' } })
    fireEvent.change(screen.getByLabelText('Price'), { target: { value: '500' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add item' }))

    await waitFor(() => {
      expect(calls).toContainEqual({
        url: '/api/staff/menu/drinks',
        method: 'POST',
        body: expect.objectContaining({ name: 'Tea', price_cents: 500 }),
      })
    })
  })

  it('creates KRW minor_units prices without multiplying by 100', async () => {
    const { calls } = installFetch({
      bar: { name: 'Won Bar', currency: 'KRW', price_exponent_mode: 'minor_units' },
      role: 'bartender',
    })
    renderPage()

    await screen.findByRole('heading', { name: 'Menu items' })
    fireEvent.change(screen.getByLabelText('Item name'), { target: { value: 'Soju' } })
    fireEvent.change(screen.getByLabelText('Price'), { target: { value: '500' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add item' }))

    await waitFor(() => {
      expect(calls).toContainEqual({
        url: '/api/staff/menu/drinks',
        method: 'POST',
        body: expect.objectContaining({ name: 'Soju', price_cents: 500 }),
      })
    })
  })

  it('keeps legacy_100 hydration and parsing for a zero-decimal bar with NULL mode', async () => {
    const { calls } = installFetch(
      {
        bar: { name: 'Legacy Yen', currency: 'JPY', price_exponent_mode: null },
        role: 'bartender',
      },
      { drinks: yenDrinks },
    )
    renderPage()

    await screen.findByRole('heading', { name: 'Menu items' })
    expect(screen.getByText('Sake').closest('li')?.textContent).toContain('¥5')
    fireEvent.click(screen.getByRole('button', { name: 'Edit item Sake' }))
    const priceInput = screen.getByLabelText('Price') as HTMLInputElement
    expect(priceInput.value).toBe('5')
    expect(priceInput.step).toBe('0.01')
    fireEvent.change(priceInput, { target: { value: '7' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save item' }))

    await waitFor(() => {
      expect(calls).toContainEqual({
        url: '/api/staff/menu/drinks/d-sake',
        method: 'PATCH',
        body: expect.objectContaining({ price_cents: 700 }),
      })
    })
  })
})
