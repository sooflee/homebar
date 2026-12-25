import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import MenuManager from '../MenuManager'

type MePayload = {
  bar: { name: string; currency: string }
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
    signOutRejects?: boolean
    categories?: CategoryFixture[]
    drinks?: DrinkFixture[]
  } = {},
) {
  const calls: Call[] = []
  const categories = [...(options.categories ?? [])]
  const drinks = [...(options.drinks ?? [])]
  const mockFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = (init?.method ?? 'GET').toUpperCase()
    const body =
      typeof init?.body === 'string' ? (JSON.parse(init.body) as unknown) : undefined
    calls.push(body === undefined ? { url, method } : { url, method, body })
    if (url === '/api/staff/me') return jsonResponse(me)
    if (url === '/api/staff/menu/categories' && method === 'GET') {
      return jsonResponse({ categories })
    }
    if (url.startsWith('/api/staff/menu/categories/') && method === 'DELETE') {
      const id = decodeURIComponent(url.slice('/api/staff/menu/categories/'.length))
      const index = categories.findIndex((category) => category.id === id)
      if (index >= 0) categories.splice(index, 1)
      for (let i = 0; i < drinks.length; i += 1) {
        if (drinks[i].category_id === id) {
          drinks[i] = { ...drinks[i], category_id: null }
        }
      }
      return jsonResponse(null, 204)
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
      }
      const created: DrinkFixture = {
        id: 'd-created',
        category_id: payload.category_id ?? null,
        name: payload.name ?? 'New drink',
        description: payload.description ?? '',
        price_cents: payload.price_cents ?? 0,
        image_url: payload.image_url ?? null,
        is_available: payload.is_available ?? true,
        sort_order: payload.sort_order ?? 0,
      }
      drinks.push(created)
      return jsonResponse({ drink: created }, 201)
    }
    if (url.startsWith('/api/staff/menu/drinks/') && method === 'PATCH') {
      const id = decodeURIComponent(url.slice('/api/staff/menu/drinks/'.length))
      const payload = (body ?? {}) as Partial<DrinkFixture>
      const index = drinks.findIndex((drink) => drink.id === id)
      const updated: DrinkFixture = {
        ...(index >= 0
          ? drinks[index]
          : {
              id,
              category_id: null,
              name: '',
              description: '',
              price_cents: 0,
              image_url: null,
              is_available: true,
              sort_order: 0,
            }),
        ...payload,
      }
      if (index >= 0) drinks[index] = updated
      return jsonResponse({ drink: updated })
    }
    if (url === '/api/staff/menu/drinks' && method === 'GET') {
      return jsonResponse({ drinks })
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
      await screen.findByRole('heading', { name: 'Drinks' })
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
    const editDrink = within(drinksSection).getByRole('button', { name: 'Edit drink Negroni' })
    expect(editDrink.textContent).toBe('Edit')
    const deleteDrink = within(drinksSection).getByRole('button', {
      name: 'Delete drink Negroni',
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

    await screen.findByRole('heading', { name: 'Drinks' })
    expect((screen.getByLabelText('Category') as HTMLSelectElement).value).toBe('cat-classics')
  })

  it('creates a drink in the default category without changing the select', async () => {
    const { calls } = installFetch(
      { bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' },
      { categories },
    )
    renderPage()

    await screen.findByRole('heading', { name: 'Drinks' })
    fireEvent.change(screen.getByLabelText('Drink name'), { target: { value: 'Negroni' } })
    fireEvent.change(screen.getByLabelText('Price'), { target: { value: '12' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add drink' }))

    await waitFor(() => {
      expect(calls).toContainEqual({
        url: '/api/staff/menu/drinks',
        method: 'POST',
        body: expect.objectContaining({ name: 'Negroni', category_id: 'cat-classics' }),
      })
    })
    // Wait for the post-submit refresh and form reset to finish before checking the select.
    await waitFor(() => {
      expect((screen.getByLabelText('Drink name') as HTMLInputElement).value).toBe('')
    })
    expect((screen.getByLabelText('Category') as HTMLSelectElement).value).toBe('cat-classics')
  })

  it('resets the category to the default after adding a drink from another category', async () => {
    const { calls } = installFetch(
      { bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' },
      { categories },
    )
    renderPage()

    await screen.findByRole('heading', { name: 'Drinks' })
    const select = screen.getByLabelText('Category') as HTMLSelectElement
    fireEvent.change(select, { target: { value: 'cat-beer' } })
    expect(select.value).toBe('cat-beer')
    fireEvent.change(screen.getByLabelText('Drink name'), { target: { value: 'House Lager' } })
    fireEvent.change(screen.getByLabelText('Price'), { target: { value: '6' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add drink' }))

    await waitFor(() => {
      expect(calls).toContainEqual({
        url: '/api/staff/menu/drinks',
        method: 'POST',
        body: expect.objectContaining({ name: 'House Lager', category_id: 'cat-beer' }),
      })
    })
    await waitFor(() => {
      expect((screen.getByLabelText('Drink name') as HTMLInputElement).value).toBe('')
    })
    expect(select.value).toBe('cat-classics')
  })

  it('falls back to the first remaining category after deleting the selected category', async () => {
    const { calls } = installFetch(
      { bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' },
      { categories },
    )
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderPage()

    await screen.findByRole('heading', { name: 'Drinks' })
    const select = screen.getByLabelText('Category') as HTMLSelectElement
    fireEvent.change(select, { target: { value: 'cat-beer' } })
    expect(select.value).toBe('cat-beer')

    fireEvent.click(screen.getByRole('button', { name: 'Delete category Beer & Wine' }))
    await waitFor(() => {
      expect(screen.queryByRole('button', { name: 'Delete category Beer & Wine' })).toBeNull()
    })
    confirmSpy.mockRestore()
    expect(select.value).toBe('cat-classics')

    fireEvent.change(screen.getByLabelText('Drink name'), { target: { value: 'House Lager' } })
    fireEvent.change(screen.getByLabelText('Price'), { target: { value: '6' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add drink' }))

    await waitFor(() => {
      expect(calls).toContainEqual({
        url: '/api/staff/menu/drinks',
        method: 'POST',
        body: expect.objectContaining({ name: 'House Lager', category_id: 'cat-classics' }),
      })
    })
  })

  it('falls back to the default when editing a drink whose category no longer exists', async () => {
    const { calls } = installFetch(
      { bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' },
      {
        categories,
        drinks: [assignedDrink('d-ghost', 'Ghost Drink', 'cat-deleted')],
      },
    )
    renderPage()

    await screen.findByRole('heading', { name: 'Drinks' })
    fireEvent.click(screen.getByRole('button', { name: 'Edit drink Ghost Drink' }))
    const select = screen.getByLabelText('Category') as HTMLSelectElement
    expect(select.value).toBe('cat-classics')

    fireEvent.click(screen.getByRole('button', { name: 'Save drink' }))
    await waitFor(() => {
      expect(calls).toContainEqual({
        url: '/api/staff/menu/drinks/d-ghost',
        method: 'PATCH',
        body: expect.objectContaining({ name: 'Ghost Drink', category_id: 'cat-classics' }),
      })
    })
  })

  it('keeps Uncategorized with an explanation when no categories exist', async () => {
    const { calls } = installFetch(
      { bar: { name: 'The Home Bar', currency: 'USD' }, role: 'bartender' },
      { categories: [] },
    )
    renderPage()

    await screen.findByRole('heading', { name: 'Drinks' })
    const select = screen.getByLabelText('Category')
    expect((select as HTMLSelectElement).value).toBe('')
    expect(select.getAttribute('aria-describedby')).toBe('drink-category-hint')
    expect(
      screen.getByText(
        'Add a category above to group new drinks; until then new drinks are saved as Uncategorized.',
      ),
    ).toBeTruthy()

    fireEvent.change(screen.getByLabelText('Drink name'), { target: { value: 'Mystery Punch' } })
    fireEvent.change(screen.getByLabelText('Price'), { target: { value: '5' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add drink' }))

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

    await screen.findByRole('heading', { name: 'Drinks' })
    const select = screen.getByLabelText('Category')
    expect((select as HTMLSelectElement).value).toBe('cat-classics')
    fireEvent.change(select, { target: { value: '' } })
    expect((select as HTMLSelectElement).value).toBe('')
    expect(screen.queryByText(/until then new drinks are saved as Uncategorized/)).toBeNull()

    fireEvent.change(screen.getByLabelText('Drink name'), { target: { value: 'Mystery Punch' } })
    fireEvent.change(screen.getByLabelText('Price'), { target: { value: '5' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add drink' }))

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

    await screen.findByRole('heading', { name: 'Drinks' })
    expect((screen.getByLabelText('Category') as HTMLSelectElement).value).toBe('cat-classics')
    fireEvent.click(screen.getByRole('button', { name: 'Edit drink Mystery Punch' }))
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
      await screen.findByRole('heading', { name: 'Drinks' })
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
