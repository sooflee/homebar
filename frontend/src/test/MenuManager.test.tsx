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
  options: {
    signOutRejects?: boolean
    categories?: CategoryFixture[]
    drinks?: DrinkFixture[]
  } = {},
) {
  const calls: Call[] = []
  const mockFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = (init?.method ?? 'GET').toUpperCase()
    calls.push({ url, method })
    if (url === '/api/staff/me') return jsonResponse(me)
    if (url === '/api/staff/menu/categories') {
      return jsonResponse({ categories: options.categories ?? [] })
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
