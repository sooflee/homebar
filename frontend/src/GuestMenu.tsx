import { useEffect, useState } from 'react'
import './GuestMenu.css'

type Bar = {
  slug: string
  name: string
  tagline: string
  currency: string
  payments_enabled: boolean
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
}

type Menu = {
  bar: Bar
  categories: Category[]
  drinks: Drink[]
}

type MenuState =
  | { status: 'loading' }
  | { status: 'not-found' }
  | { status: 'error' }
  | { status: 'ready'; menu: Menu }

function formatPrice(priceCents: number, currency: string): string {
  if (priceCents === 0) {
    return 'Free'
  }
  try {
    return new Intl.NumberFormat('en-US', { style: 'currency', currency }).format(
      priceCents / 100,
    )
  } catch {
    return `${currency} ${(priceCents / 100).toFixed(2)}`
  }
}

type Section = { id: string | null; name: string; drinks: Drink[] }

function groupDrinks(menu: Menu): Section[] {
  const knownCategoryIds = new Set(menu.categories.map((category) => category.id))
  const sections: Section[] = menu.categories
    .map((category) => ({
      id: category.id,
      name: category.name,
      drinks: menu.drinks.filter((drink) => drink.category_id === category.id),
    }))
    .filter((section) => section.drinks.length > 0)

  const otherDrinks = menu.drinks.filter(
    (drink) => drink.category_id === null || !knownCategoryIds.has(drink.category_id),
  )
  if (otherDrinks.length > 0) {
    sections.push({ id: null, name: 'Other', drinks: otherDrinks })
  }
  return sections
}

function GuestMenu({ slug }: { slug: string }) {
  const [state, setState] = useState<MenuState>({ status: 'loading' })

  useEffect(() => {
    let cancelled = false

    async function load() {
      try {
        const res = await fetch(`/api/bars/${encodeURIComponent(slug)}`)
        if (cancelled) return
        if (res.status === 404) {
          setState({ status: 'not-found' })
          return
        }
        if (!res.ok) {
          setState({ status: 'error' })
          return
        }
        const menu = (await res.json()) as Menu
        if (!cancelled) {
          setState({ status: 'ready', menu })
        }
      } catch {
        if (!cancelled) {
          setState({ status: 'error' })
        }
      }
    }

    void load()
    return () => {
      cancelled = true
    }
  }, [slug])

  if (state.status === 'loading') {
    return (
      <main className="menu">
        <p className="menu-status">Loading menu…</p>
      </main>
    )
  }
  if (state.status === 'not-found') {
    return (
      <main className="menu">
        <p className="menu-status">Bar not found</p>
      </main>
    )
  }
  if (state.status === 'error') {
    return (
      <main className="menu">
        <p className="menu-status">Could not load menu</p>
      </main>
    )
  }

  const { menu } = state
  const sections = groupDrinks(menu)

  return (
    <main className="menu">
      <header className="menu-header">
        <h1>{menu.bar.name}</h1>
        {menu.bar.tagline && <p className="menu-tagline">{menu.bar.tagline}</p>}
      </header>

      <div className="menu-sections">
        {sections.map((section) => (
          <section key={section.id ?? 'other'} className="menu-section">
            <h2 className="menu-category">{section.name}</h2>
            <ul className="menu-drinks">
              {section.drinks.map((drink) => (
                <li
                  key={drink.id}
                  className={drink.is_available ? 'drink' : 'drink drink--soldout'}
                >
                  {drink.image_url && (
                    <img className="drink-thumb" src={drink.image_url} alt="" />
                  )}
                  <div className="drink-info">
                    <div className="drink-heading">
                      <span className="drink-name">{drink.name}</span>
                      {!drink.is_available && (
                        <span className="drink-soldout">Sold out</span>
                      )}
                    </div>
                    {drink.description && (
                      <p className="drink-description">{drink.description}</p>
                    )}
                  </div>
                  <span className="drink-price">
                    {formatPrice(drink.price_cents, menu.bar.currency)}
                  </span>
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>

      <div className="cart-bar">
        <button type="button" className="cart-button" disabled>
          Cart
        </button>
      </div>
    </main>
  )
}

export default GuestMenu
