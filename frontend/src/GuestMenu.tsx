import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import FeedbackForm from './FeedbackForm'
import { trackFunnelEvent } from './funnelAnalytics'
import { getGuestToken } from './guestToken'
import { formatMoney } from './money'
import { statusLabel } from './orderStatus'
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

type PlacedOrder = {
  id: string
  status: string
  total_cents: number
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
  const [cart, setCart] = useState<Record<string, number>>({})
  const [cartOpen, setCartOpen] = useState(false)
  const [guestName, setGuestName] = useState('')
  const [orderNote, setOrderNote] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [placedOrder, setPlacedOrder] = useState<PlacedOrder | null>(null)
  const trackedMenuSlug = useRef<string | null>(null)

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
          if (trackedMenuSlug.current !== slug) {
            trackedMenuSlug.current = slug
            trackFunnelEvent('menu_viewed', slug)
          }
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
      <main className="menu-error">
        <h1>Bar not found</h1>
        <p>
          We couldn&apos;t find a bar at this link. Check the link for typos, or{' '}
          <Link to="/">Back to Homebar</Link>.
        </p>
      </main>
    )
  }
  if (state.status === 'error') {
    return (
      <main className="menu-error">
        <h1>Could not load menu</h1>
        <p>
          Something went wrong while loading this menu. Please try again later, or{' '}
          <Link to="/">Back to Homebar</Link>.
        </p>
      </main>
    )
  }

  const { menu } = state
  const sections = groupDrinks(menu)
  const drinksById = new Map(menu.drinks.map((drink) => [drink.id, drink]))
  const cartLines = Object.entries(cart)
    .map(([drinkId, quantity]) => {
      const drink = drinksById.get(drinkId)
      return drink ? { drink, quantity } : null
    })
    .filter((line): line is { drink: Drink; quantity: number } => line !== null)
  const cartCount = cartLines.reduce((sum, line) => sum + line.quantity, 0)
  const cartTotalCents = cartLines.reduce(
    (sum, line) => sum + line.drink.price_cents * line.quantity,
    0,
  )

  function addDrink(drinkId: string) {
    setPlacedOrder(null)
    setCart((current) => {
      const next = Math.min((current[drinkId] ?? 0) + 1, 99)
      return { ...current, [drinkId]: next }
    })
  }

  function changeQuantity(drinkId: string, delta: number) {
    setCart((current) => {
      const next = (current[drinkId] ?? 0) + delta
      if (next <= 0) {
        const copy = { ...current }
        delete copy[drinkId]
        if (Object.keys(copy).length === 0) {
          setCartOpen(false)
        }
        return copy
      }
      return { ...current, [drinkId]: Math.min(next, 99) }
    })
  }

  function openCart() {
    setError('')
    setCartOpen(true)
    trackFunnelEvent('cart_opened', slug)
  }

  function closeCart() {
    setError('')
    setCartOpen(false)
  }

  async function placeOrder() {
    if (cartLines.length === 0) return
    setSubmitting(true)
    setError('')
    try {
      const res = await fetch(`/api/bars/${encodeURIComponent(slug)}/orders`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          guest_token: getGuestToken(),
          guest_name: guestName.trim(),
          note: orderNote.trim(),
          items: cartLines.map(({ drink, quantity }) => ({
            drink_id: drink.id,
            quantity,
          })),
        }),
      })
      if (res.status === 201) {
        const order = (await res.json()) as PlacedOrder
        trackFunnelEvent('order_placed', slug)
        setCart({})
        setGuestName('')
        setOrderNote('')
        setCartOpen(false)
        setPlacedOrder(order)
        return
      }
      let detail = 'Could not place order'
      try {
        const body = (await res.json()) as { detail?: unknown }
        if (typeof body.detail === 'string') {
          detail = body.detail
        }
      } catch {
        // Ignore non-JSON error bodies and keep the fallback message.
      }
      setError(detail)
    } catch {
      setError('Could not place order')
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <main className="menu">
      <header className="menu-header">
        <h1>{menu.bar.name}</h1>
        {menu.bar.tagline && <p className="menu-tagline">{menu.bar.tagline}</p>}
        <div className="feedback-header-group">
          <Link
            to={`/b/${encodeURIComponent(slug)}/orders`}
            className="menu-orders-link"
          >
            My orders
          </Link>
          <FeedbackForm endpoint={`/api/bars/${encodeURIComponent(slug)}/feedback`} />
        </div>
      </header>

      {placedOrder && (
        <section className="order-success" role="status">
          <h2>Order placed</h2>
          <p>Status: {statusLabel(placedOrder.status)}</p>
          <p>Total: {formatMoney(placedOrder.total_cents, menu.bar.currency)}</p>
          <div className="order-success-actions">
            <Link
              to={`/b/${encodeURIComponent(slug)}/orders`}
              className="order-success-primary"
            >
              Track order
            </Link>
            <button
              type="button"
              className="order-success-button"
              onClick={() => setPlacedOrder(null)}
            >
              Back to menu
            </button>
          </div>
        </section>
      )}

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
                    {formatMoney(drink.price_cents, menu.bar.currency)}
                  </span>
                  {drink.is_available && (
                    <button
                      type="button"
                      className="drink-add"
                      aria-label={`Add ${drink.name}`}
                      onClick={() => addDrink(drink.id)}
                    >
                      Add
                    </button>
                  )}
                </li>
              ))}
            </ul>
          </section>
        ))}
      </div>

      {cartOpen && (
        <div className="cart-overlay">
          <div
            className="cart-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="cart-heading"
          >
            <div className="cart-dialog-header">
              <h2 id="cart-heading">Your cart</h2>
              <button type="button" className="cart-close" onClick={closeCart}>
                Close
              </button>
            </div>
            <ul className="cart-lines">
              {cartLines.map(({ drink, quantity }) => (
                <li key={drink.id} className="cart-line">
                  <div className="cart-line-info">
                    <span className="cart-line-name">{drink.name}</span>
                    <span className="cart-line-price">
                      {formatMoney(drink.price_cents * quantity, menu.bar.currency)}
                    </span>
                  </div>
                  <div className="cart-stepper">
                    <button
                      type="button"
                      aria-label={`Decrease ${drink.name}`}
                      onClick={() => changeQuantity(drink.id, -1)}
                    >
                      −
                    </button>
                    <span className="cart-qty">{quantity}</span>
                    <button
                      type="button"
                      aria-label={`Increase ${drink.name}`}
                      onClick={() => changeQuantity(drink.id, 1)}
                      disabled={quantity >= 99}
                    >
                      +
                    </button>
                  </div>
                </li>
              ))}
            </ul>
            <div className="cart-total-row">
              <span>Total</span>
              <span className="cart-total">
                {formatMoney(cartTotalCents, menu.bar.currency)}
              </span>
            </div>
            <div className="cart-field">
              <label htmlFor="cart-name">Name (optional)</label>
              <input
                id="cart-name"
                type="text"
                maxLength={100}
                value={guestName}
                onChange={(event) => setGuestName(event.target.value)}
              />
            </div>
            <div className="cart-field">
              <label htmlFor="cart-note">Order note (optional)</label>
              <textarea
                id="cart-note"
                maxLength={500}
                rows={2}
                value={orderNote}
                onChange={(event) => setOrderNote(event.target.value)}
              />
            </div>
            {error && (
              <p className="cart-error" role="alert">
                {error}
              </p>
            )}
            {/* A future pay/checkout button goes here, gated on menu.bar.payments_enabled.
                No payment provider exists yet, so no pay control is rendered today. */}
            <button
              type="button"
              className="place-order-button"
              onClick={() => void placeOrder()}
              disabled={submitting}
            >
              {submitting ? 'Placing order…' : 'Place order'}
            </button>
          </div>
        </div>
      )}

      <div className="cart-bar">
        <button
          type="button"
          className="cart-button"
          disabled={cartCount === 0}
          onClick={openCart}
        >
          {cartCount === 0 ? 'Cart' : `Cart (${cartCount})`}
        </button>
      </div>
    </main>
  )
}

export default GuestMenu
