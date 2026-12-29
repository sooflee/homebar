import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import {
  formatMoney,
  formatMoneyInput,
  moneyInputStep,
  normalizeMoneyMode,
  parseMoneyToMinorUnits,
} from './money'
import type { MoneyMode } from './money'
import { itemKind, itemKindLabel } from './menuItemKind'
import type { ItemKind } from './menuItemKind'
import StaffSignInRequired from './StaffSignInRequired'
import { usePageTitle } from './usePageTitle'
import './MenuManager.css'

type Bar = {
  name: string
  currency: string
  price_exponent_mode?: MoneyMode | null
}

type Category = {
  id: string
  name: string
  sort_order: number
}

type Drink = {
  id: string
  category_id: string | null
  name: string
  description: string
  price_cents: number
  image_url: string | null
  is_available: boolean
  sort_order: number
  kind?: ItemKind | null
}

type LoadStatus = 'loading' | 'unauthenticated' | 'error' | 'ready'

type MutationResult = { kind: 'ok' } | { kind: 'unauth' } | { kind: 'error'; message: string }

type DrinkGroup = { id: string | null; name: string; drinks: Drink[] }

function sortCategories(categories: Category[]): Category[] {
  return [...categories].sort((a, b) => a.sort_order - b.sort_order)
}

function groupDrinks(categories: Category[], drinks: Drink[]): DrinkGroup[] {
  const sortedCategories = sortCategories(categories)
  const knownCategoryIds = new Set(sortedCategories.map((category) => category.id))
  const groups: DrinkGroup[] = sortedCategories
    .map((category) => ({
      id: category.id,
      name: category.name,
      drinks: drinks.filter((drink) => drink.category_id === category.id),
    }))
    .filter((group) => group.drinks.length > 0)

  const uncategorized = drinks.filter(
    (drink) => drink.category_id === null || !knownCategoryIds.has(drink.category_id),
  )
  if (uncategorized.length > 0) {
    groups.push({ id: null, name: 'Uncategorized', drinks: uncategorized })
  }
  return groups
}

export default function MenuManager() {
  const navigate = useNavigate()
  const [status, setStatus] = useState<LoadStatus>('loading')
  usePageTitle(status === 'unauthenticated' ? 'Staff sign in required' : 'Menu manager')
  const [bar, setBar] = useState<Bar | null>(null)
  const currency = bar?.currency ?? 'USD'
  const moneyMode = normalizeMoneyMode(bar?.price_exponent_mode)
  const [role, setRole] = useState('bartender')
  const [signingOut, setSigningOut] = useState(false)
  const [categories, setCategories] = useState<Category[]>([])
  const [drinks, setDrinks] = useState<Drink[]>([])

  const [categoryName, setCategoryName] = useState('')
  const [categorySortOrder, setCategorySortOrder] = useState('0')
  const [editingCategoryId, setEditingCategoryId] = useState<string | null>(null)
  const [categoryError, setCategoryError] = useState<string | null>(null)
  const [categoryBusy, setCategoryBusy] = useState(false)

  const [drinkName, setDrinkName] = useState('')
  const [drinkKind, setDrinkKind] = useState<ItemKind>('drink')
  const [drinkCategoryId, setDrinkCategoryId] = useState<string | null>(null)
  const [drinkDescription, setDrinkDescription] = useState('')
  const [drinkPrice, setDrinkPrice] = useState('')
  const [drinkImageUrl, setDrinkImageUrl] = useState('')
  const [drinkSortOrder, setDrinkSortOrder] = useState('0')
  const [drinkAvailable, setDrinkAvailable] = useState(true)
  const [editingDrinkId, setEditingDrinkId] = useState<string | null>(null)
  const [drinkError, setDrinkError] = useState<string | null>(null)
  const [drinkBusy, setDrinkBusy] = useState(false)

  const [reloadKey, setReloadKey] = useState(0)

  useEffect(() => {
    let cancelled = false
    async function load() {
      try {
        const meRes = await fetch('/api/staff/me')
        if (cancelled) return
        if (meRes.status === 401) {
          setStatus('unauthenticated')
          return
        }
        if (!meRes.ok) {
          setStatus('error')
          return
        }
        const me = (await meRes.json()) as { bar: Bar; role?: string }
        const [categoriesRes, drinksRes] = await Promise.all([
          fetch('/api/staff/menu/categories'),
          fetch('/api/staff/menu/drinks'),
        ])
        if (cancelled) return
        if (categoriesRes.status === 401 || drinksRes.status === 401) {
          setStatus('unauthenticated')
          return
        }
        if (!categoriesRes.ok || !drinksRes.ok) {
          setStatus('error')
          return
        }
        const categoriesBody = (await categoriesRes.json()) as { categories: Category[] }
        const drinksBody = (await drinksRes.json()) as { drinks: Drink[] }
        if (cancelled) return
        setBar(me.bar)
        setRole(me.role ?? 'bartender')
        setCategories(categoriesBody.categories)
        setDrinks(drinksBody.drinks)
        setStatus('ready')
      } catch {
        if (!cancelled) {
          setStatus('error')
        }
      }
    }
    void load()
    return () => {
      cancelled = true
    }
  }, [reloadKey])

  async function refreshLists(): Promise<'ok' | 'unauth' | 'error'> {
    try {
      const [categoriesRes, drinksRes] = await Promise.all([
        fetch('/api/staff/menu/categories'),
        fetch('/api/staff/menu/drinks'),
      ])
      if (categoriesRes.status === 401 || drinksRes.status === 401) {
        setStatus('unauthenticated')
        return 'unauth'
      }
      if (!categoriesRes.ok || !drinksRes.ok) {
        return 'error'
      }
      const categoriesBody = (await categoriesRes.json()) as { categories: Category[] }
      const drinksBody = (await drinksRes.json()) as { drinks: Drink[] }
      setCategories(categoriesBody.categories)
      setDrinks(drinksBody.drinks)
      return 'ok'
    } catch {
      return 'error'
    }
  }

  async function apiMutate(
    url: string,
    method: string,
    body: unknown,
    fallback: string,
  ): Promise<MutationResult> {
    try {
      const init: RequestInit = { method }
      if (body !== undefined) {
        init.headers = { 'Content-Type': 'application/json' }
        init.body = JSON.stringify(body)
      }
      const response = await fetch(url, init)
      if (response.status === 401) {
        setStatus('unauthenticated')
        return { kind: 'unauth' }
      }
      if (!response.ok) {
        let message = fallback
        try {
          const data = (await response.json()) as { detail?: unknown }
          if (typeof data.detail === 'string') {
            message = data.detail
          }
        } catch {
          // Keep the generic message when the error body is not JSON.
        }
        return { kind: 'error', message }
      }
      const refreshed = await refreshLists()
      if (refreshed === 'unauth') {
        return { kind: 'unauth' }
      }
      if (refreshed === 'error') {
        return { kind: 'error', message: 'Could not load menu.' }
      }
      return { kind: 'ok' }
    } catch {
      return { kind: 'error', message: fallback }
    }
  }

  function resetCategoryForm() {
    setCategoryName('')
    setCategorySortOrder('0')
    setEditingCategoryId(null)
  }

  function resetDrinkForm() {
    setDrinkName('')
    setDrinkKind('drink')
    setDrinkCategoryId(null)
    setDrinkDescription('')
    setDrinkPrice('')
    setDrinkImageUrl('')
    setDrinkSortOrder('0')
    setDrinkAvailable(true)
    setEditingDrinkId(null)
  }

  function startEditCategory(category: Category) {
    setEditingCategoryId(category.id)
    setCategoryName(category.name)
    setCategorySortOrder(String(category.sort_order))
    setCategoryError(null)
  }

  function startEditDrink(drink: Drink) {
    setEditingDrinkId(drink.id)
    setDrinkName(drink.name)
    setDrinkKind(itemKind(drink))
    setDrinkCategoryId(drink.category_id ?? '')
    setDrinkDescription(drink.description)
    setDrinkPrice(formatMoneyInput(drink.price_cents, currency, { mode: moneyMode }))
    setDrinkImageUrl(drink.image_url ?? '')
    setDrinkSortOrder(String(drink.sort_order))
    setDrinkAvailable(drink.is_available)
    setDrinkError(null)
  }

  async function handleCategorySubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (categoryBusy) return
    setCategoryError(null)
    const sortOrder = categorySortOrder.trim() === '' ? 0 : Number(categorySortOrder)
    if (!Number.isInteger(sortOrder)) {
      setCategoryError('Sort order must be an integer')
      return
    }
    setCategoryBusy(true)
    const payload = { name: categoryName, sort_order: sortOrder }
    const result =
      editingCategoryId === null
        ? await apiMutate('/api/staff/menu/categories', 'POST', payload, 'Could not add category.')
        : await apiMutate(
            `/api/staff/menu/categories/${encodeURIComponent(editingCategoryId)}`,
            'PATCH',
            payload,
            'Could not save category.',
          )
    setCategoryBusy(false)
    if (result.kind === 'error') {
      setCategoryError(result.message)
      return
    }
    if (result.kind === 'ok') {
      resetCategoryForm()
    }
  }

  async function deleteCategory(id: string) {
    if (!window.confirm('Delete this category? Its menu items will become uncategorized.')) {
      return
    }
    setCategoryError(null)
    const result = await apiMutate(
      `/api/staff/menu/categories/${encodeURIComponent(id)}`,
      'DELETE',
      undefined,
      'Could not delete category.',
    )
    if (result.kind === 'error') {
      setCategoryError(result.message)
      return
    }
    if (result.kind === 'ok') {
      if (editingCategoryId === id) {
        resetCategoryForm()
      }
      if (drinkCategoryId === id) {
        setDrinkCategoryId(null)
      }
    }
  }

  async function handleDrinkSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (drinkBusy) return
    setDrinkError(null)
    const priceText = drinkPrice.trim()
    const priceCents = parseMoneyToMinorUnits(priceText, currency, { mode: moneyMode })
    if (priceCents === null) {
      setDrinkError('Enter a valid price of 0 or more.')
      return
    }
    const sortOrder = drinkSortOrder.trim() === '' ? 0 : Number(drinkSortOrder)
    if (!Number.isInteger(sortOrder)) {
      setDrinkError('Sort order must be an integer')
      return
    }
    const imageUrl = drinkImageUrl.trim()
    const payload = {
      name: drinkName,
      kind: drinkKind,
      category_id: effectiveCategoryId === '' ? null : effectiveCategoryId,
      description: drinkDescription,
      price_cents: priceCents,
      image_url: imageUrl === '' ? null : imageUrl,
      is_available: drinkAvailable,
      sort_order: sortOrder,
    }
    setDrinkBusy(true)
    const result =
      editingDrinkId === null
        ? await apiMutate('/api/staff/menu/drinks', 'POST', payload, 'Could not add item.')
        : await apiMutate(
            `/api/staff/menu/drinks/${encodeURIComponent(editingDrinkId)}`,
            'PATCH',
            payload,
            'Could not save item.',
          )
    setDrinkBusy(false)
    if (result.kind === 'error') {
      setDrinkError(result.message)
      return
    }
    if (result.kind === 'ok') {
      resetDrinkForm()
    }
  }

  async function toggleDrink(drink: Drink) {
    setDrinkError(null)
    const result = await apiMutate(
      `/api/staff/menu/drinks/${encodeURIComponent(drink.id)}`,
      'PATCH',
      { is_available: !drink.is_available },
      'Could not update availability.',
    )
    if (result.kind === 'error') {
      setDrinkError(result.message)
    }
    if (result.kind === 'ok' && editingDrinkId === drink.id) {
      setDrinkAvailable(!drink.is_available)
    }
  }

  async function deleteDrink(id: string) {
    if (!window.confirm('Delete this menu item?')) {
      return
    }
    setDrinkError(null)
    const result = await apiMutate(
      `/api/staff/menu/drinks/${encodeURIComponent(id)}`,
      'DELETE',
      undefined,
      'Could not delete item.',
    )
    if (result.kind === 'error') {
      setDrinkError(result.message)
      return
    }
    if (result.kind === 'ok' && editingDrinkId === id) {
      resetDrinkForm()
    }
  }

  async function handleSignOut() {
    if (signingOut) return
    setSigningOut(true)
    try {
      if (role === 'admin') {
        await fetch('/api/auth/logout', { method: 'POST' })
      } else {
        await fetch('/api/staff/session', { method: 'DELETE' })
      }
    } catch {
      // Navigate to sign-in even if the request could not complete.
    }
    navigate(role === 'admin' ? '/login' : '/staff', { replace: true })
  }

  if (status === 'unauthenticated') {
    return (
      <main className="menu-manager">
        <StaffSignInRequired />
      </main>
    )
  }

  const sortedCategories = sortCategories(categories)
  const defaultCategoryId = sortedCategories[0]?.id ?? ''
  const effectiveCategoryId =
    drinkCategoryId === null
      ? defaultCategoryId
      : drinkCategoryId === '' || categories.some((category) => category.id === drinkCategoryId)
        ? drinkCategoryId
        : defaultCategoryId
  const noCategories = categories.length === 0

  return (
    <main className="menu-manager">
      <header className="menu-manager-header">
        <div>
          <h1>Menu manager</h1>
          {status === 'ready' && bar !== null && <p className="bar-name">{bar.name}</p>}
        </div>
        {status === 'ready' && (
          <nav className="menu-manager-nav" aria-label="Staff navigation">
            {role === 'admin' && (
              <Link to="/admin" className="menu-nav-link">
                Back to admin
              </Link>
            )}
            <Link to="/staff/queue" className="menu-nav-link">
              Order queue
            </Link>
            <button
              type="button"
              disabled={signingOut}
              onClick={() => void handleSignOut()}
            >
              Sign out
            </button>
          </nav>
        )}
      </header>

      {status === 'loading' && <p className="loading">Loading menu…</p>}

      {status === 'error' && (
        <div className="load-error">
          <p role="alert">Could not load menu.</p>
          <button
            type="button"
            onClick={() => {
              setStatus('loading')
              setReloadKey((key) => key + 1)
            }}
          >
            Retry
          </button>
        </div>
      )}

      {status === 'ready' && (
        <>
          <section className="menu-section menu-section-categories" aria-labelledby="categories-heading">
            <h2 id="categories-heading">Categories</h2>
            <form className="menu-form" onSubmit={handleCategorySubmit}>
              <div className="field">
                <label htmlFor="category-name">Category name</label>
                <input
                  id="category-name"
                  type="text"
                  value={categoryName}
                  onChange={(event) => setCategoryName(event.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="category-sort-order">Sort order</label>
                <input
                  id="category-sort-order"
                  type="number"
                  value={categorySortOrder}
                  onChange={(event) => setCategorySortOrder(event.target.value)}
                />
              </div>
              {categoryError !== null && (
                <p className="error" role="alert">
                  {categoryError}
                </p>
              )}
              <div className="form-actions">
                <button type="submit" disabled={categoryBusy}>
                  {editingCategoryId === null ? 'Add category' : 'Save category'}
                </button>
                {editingCategoryId !== null && (
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => {
                      resetCategoryForm()
                      setCategoryError(null)
                    }}
                  >
                    Cancel
                  </button>
                )}
              </div>
            </form>

            {categories.length === 0 ? (
              <p className="empty">No categories yet.</p>
            ) : (
              <ul className="menu-list">
                {categories.map((category) => (
                  <li key={category.id} className="menu-item">
                    <div className="item-main">
                      <strong>{category.name}</strong>
                      <span className="item-meta">Sort order {category.sort_order}</span>
                    </div>
                    <div className="item-actions">
                      <button
                        type="button"
                        aria-label={`Edit category ${category.name}`}
                        onClick={() => startEditCategory(category)}
                      >
                        Edit
                      </button>
                      <button
                        type="button"
                        className="danger"
                        aria-label={`Delete category ${category.name}`}
                        onClick={() => void deleteCategory(category.id)}
                      >
                        Delete
                      </button>
                    </div>
                  </li>
                ))}
              </ul>
            )}
          </section>

          <section className="menu-section menu-section-drinks" aria-labelledby="menu-items-heading">
            <h2 id="menu-items-heading">Menu items</h2>
            <form className="menu-form" onSubmit={handleDrinkSubmit}>
              <div className="field">
                <label htmlFor="drink-name">Item name</label>
                <input
                  id="drink-name"
                  type="text"
                  value={drinkName}
                  onChange={(event) => setDrinkName(event.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="drink-kind">Kind</label>
                <select
                  id="drink-kind"
                  value={drinkKind}
                  onChange={(event) => setDrinkKind(event.target.value as ItemKind)}
                >
                  <option value="drink">Drink</option>
                  <option value="food">Food</option>
                </select>
              </div>
              <div className="field">
                <label htmlFor="drink-category">Category</label>
                <select
                  id="drink-category"
                  value={effectiveCategoryId}
                  aria-describedby={noCategories ? 'drink-category-hint' : undefined}
                  onChange={(event) => setDrinkCategoryId(event.target.value)}
                >
                  <option value="">Uncategorized</option>
                  {categories.map((category) => (
                    <option key={category.id} value={category.id}>
                      {category.name}
                    </option>
                  ))}
                </select>
                {noCategories && (
                  <p id="drink-category-hint" className="field-hint">
                    Add a category above to group new menu items; until then new items are
                    saved as Uncategorized.
                  </p>
                )}
              </div>
              <div className="field">
                <label htmlFor="drink-description">Description</label>
                <textarea
                  id="drink-description"
                  rows={2}
                  value={drinkDescription}
                  onChange={(event) => setDrinkDescription(event.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="drink-price">Price</label>
                <input
                  id="drink-price"
                  type="number"
                  step={moneyInputStep(currency, { mode: moneyMode })}
                  min="0"
                  inputMode="decimal"
                  value={drinkPrice}
                  onChange={(event) => setDrinkPrice(event.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="drink-image-url">Image URL</label>
                <input
                  id="drink-image-url"
                  type="text"
                  value={drinkImageUrl}
                  onChange={(event) => setDrinkImageUrl(event.target.value)}
                />
              </div>
              <div className="field">
                <label htmlFor="drink-sort-order">Sort order</label>
                <input
                  id="drink-sort-order"
                  type="number"
                  value={drinkSortOrder}
                  onChange={(event) => setDrinkSortOrder(event.target.value)}
                />
              </div>
              <div className="field field-checkbox">
                <label htmlFor="drink-available" className="checkbox-label">
                  <input
                    id="drink-available"
                    type="checkbox"
                    checked={drinkAvailable}
                    onChange={(event) => setDrinkAvailable(event.target.checked)}
                  />
                  <span>Available</span>
                </label>
              </div>
              {drinkError !== null && (
                <p className="error" role="alert">
                  {drinkError}
                </p>
              )}
              <div className="form-actions">
                <button type="submit" disabled={drinkBusy}>
                  {editingDrinkId === null ? 'Add item' : 'Save item'}
                </button>
                {editingDrinkId !== null && (
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => {
                      resetDrinkForm()
                      setDrinkError(null)
                    }}
                  >
                    Cancel
                  </button>
                )}
              </div>
            </form>

            {drinks.length === 0 ? (
              <p className="empty">No menu items yet.</p>
            ) : (
              groupDrinks(categories, drinks).map((group) => (
                <div key={group.id ?? 'uncategorized'} className="drink-group">
                  <h3 className="drink-group-heading">{group.name}</h3>
                  <ul className="menu-list">
                    {group.drinks.map((drink) => {
                      const categoryName =
                        categories.find((category) => category.id === drink.category_id)?.name ??
                        'Uncategorized'
                      return (
                        <li key={drink.id} className="menu-item">
                          <div className="item-main">
                            <strong>{drink.name}</strong>
                            <span className="item-price">
                              {formatMoney(drink.price_cents, currency, { mode: moneyMode })}
                            </span>
                            <span className="item-meta">{categoryName}</span>
                            <span className="item-kind">
                              {itemKindLabel(itemKind(drink))}
                            </span>
                            <span
                              className={
                                drink.is_available
                                  ? 'status status-available'
                                  : 'status status-soldout'
                              }
                            >
                              {drink.is_available ? 'Available' : 'Sold out'}
                            </span>
                          </div>
                          {drink.description !== '' && (
                            <p className="item-description">{drink.description}</p>
                          )}
                          <div className="item-actions">
                            <button
                              type="button"
                              aria-label={`${
                                drink.is_available ? 'Mark sold out' : 'Mark available'
                              } ${drink.name}`}
                              onClick={() => void toggleDrink(drink)}
                            >
                              {drink.is_available ? 'Mark sold out' : 'Mark available'}
                            </button>
                            <button
                              type="button"
                              aria-label={`Edit item ${drink.name}`}
                              onClick={() => startEditDrink(drink)}
                            >
                              Edit
                            </button>
                            <button
                              type="button"
                              className="danger"
                              aria-label={`Delete item ${drink.name}`}
                              onClick={() => void deleteDrink(drink.id)}
                            >
                              Delete
                            </button>
                          </div>
                        </li>
                      )
                    })}
                  </ul>
                </div>
              ))
            )}
          </section>
        </>
      )}
    </main>
  )
}
