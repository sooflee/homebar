import { useEffect, useRef, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import FeedbackForm from './FeedbackForm'
import GuestEntryForm from './GuestEntryForm'
import { trackFunnelEvent } from './funnelAnalytics'
import { getGuestToken } from './guestToken'
import { itemKind, itemKindLabel } from './menuItemKind'
import type { ItemKind } from './menuItemKind'
import { formatMoney, normalizeMoneyMode, paymentStatusLabel } from './money'
import type { MoneyMode } from './money'
import { statusLabel } from './orderStatus'
import { useModalDialog } from './useModalDialog'
import { usePageTitle } from './usePageTitle'
import './GuestMenu.css'

type Bar = {
  slug: string
  name: string
  tagline: string
  currency: string
  payments_enabled: boolean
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

type Menu = {
  bar: Bar
  categories: Category[]
  drinks: Drink[]
  table?: { id: string; label: string } | null
}

type MenuState =
  | { status: 'loading' }
  | { status: 'not-found' }
  | { status: 'table-unavailable' }
  | { status: 'error' }
  | { status: 'ready'; menu: Menu }

type PlacedOrderItem = {
  drink_name: string
  quantity: number
  note: string
}

type PlacedOrder = {
  id: string
  status: string
  payment_status: string
  total_cents: number
  currency: string
  price_exponent_mode: MoneyMode
  guest_name: string
  note: string
  table_id?: string | null
  table_label?: string | null
  items: PlacedOrderItem[]
}

type CartLine = {
  quantity: number
  note: string
}

type ReorderItem = {
  drink_id: string | null
  drink_name: string
  quantity: number
  note: string
}

type ReorderOrder = {
  items: ReorderItem[]
}

type Section = { id: string | null; name: string; drinks: Drink[] }
type KindGroup = { kind: ItemKind; label: string; sections: Section[] }

function parseReorderOrder(data: unknown): ReorderOrder | null {
  if (typeof data !== 'object' || data === null) return null
  const items = (data as { items?: unknown }).items
  if (!Array.isArray(items)) return null
  const parsed: ReorderItem[] = []
  for (const raw of items) {
    if (typeof raw !== 'object' || raw === null) return null
    const item = raw as Record<string, unknown>
    const drinkId = item.drink_id
    const drinkName = item.drink_name
    const quantity = item.quantity
    if (drinkId !== null && typeof drinkId !== 'string') return null
    if (typeof drinkName !== 'string') return null
    if (typeof quantity !== 'number' || !Number.isFinite(quantity) || quantity <= 0) {
      return null
    }
    const note = typeof item.note === 'string' ? item.note : ''
    parsed.push({ drink_id: drinkId, drink_name: drinkName, quantity, note })
  }
  return { items: parsed }
}

function parsePlacedOrder(data: unknown): PlacedOrder {
  if (typeof data !== 'object' || data === null) {
    return {
      id: '',
      status: '',
      payment_status: '',
      total_cents: 0,
      currency: '',
      price_exponent_mode: 'legacy_100',
      guest_name: '',
      note: '',
      items: [],
    }
  }
  const order = data as Record<string, unknown>
  const items: PlacedOrderItem[] = []
  if (Array.isArray(order.items)) {
    for (const raw of order.items) {
      if (typeof raw !== 'object' || raw === null) continue
      const item = raw as Record<string, unknown>
      if (typeof item.drink_name !== 'string') continue
      if (
        typeof item.quantity !== 'number' ||
        !Number.isFinite(item.quantity) ||
        item.quantity <= 0
      ) {
        continue
      }
      items.push({
        drink_name: item.drink_name,
        quantity: item.quantity,
        note: typeof item.note === 'string' ? item.note : '',
      })
    }
  }
  return {
    id: typeof order.id === 'string' ? order.id : '',
    status: typeof order.status === 'string' ? order.status : '',
    payment_status: typeof order.payment_status === 'string' ? order.payment_status : '',
    total_cents:
      typeof order.total_cents === 'number' && Number.isFinite(order.total_cents)
        ? order.total_cents
        : 0,
    currency: typeof order.currency === 'string' ? order.currency : '',
    price_exponent_mode: normalizeMoneyMode(order.price_exponent_mode),
    guest_name: typeof order.guest_name === 'string' ? order.guest_name : '',
    note: typeof order.note === 'string' ? order.note : '',
    table_id: typeof order.table_id === 'string' ? order.table_id : null,
    table_label: typeof order.table_label === 'string' ? order.table_label : null,
    items,
  }
}

function parseUnavailableDrinkIds(value: unknown): string[] {
  if (!Array.isArray(value)) return []
  return value.filter(
    (id): id is string => typeof id === 'string' && id.trim().length > 0,
  )
}

function buildReorderCart(
  order: ReorderOrder,
  menu: Menu,
): { cart: Record<string, CartLine>; skipped: string[] } {
  const drinksById = new Map(menu.drinks.map((drink) => [drink.id, drink]))
  const cart: Record<string, CartLine> = {}
  const skipped: string[] = []
  for (const item of order.items) {
    const drink = item.drink_id ? drinksById.get(item.drink_id) : undefined
    if (!drink || !drink.is_available) {
      skipped.push(drink ? drink.name : item.drink_name)
      continue
    }
    const existing = cart[drink.id]
    const note = (existing?.note || item.note).slice(0, 200)
    cart[drink.id] = {
      quantity: Math.min((existing?.quantity ?? 0) + item.quantity, 99),
      note,
    }
  }
  return { cart, skipped }
}

function groupDrinks(menu: Menu): KindGroup[] {
  const knownCategoryIds = new Set(menu.categories.map((category) => category.id))
  const groups: KindGroup[] = []
  for (const kind of ['food', 'drink'] as const) {
    const items = menu.drinks.filter((drink) => itemKind(drink) === kind)
    if (items.length === 0) continue
    const sections: Section[] = menu.categories
      .map((category) => ({
        id: category.id,
        name: category.name,
        drinks: items.filter((drink) => drink.category_id === category.id),
      }))
      .filter((section) => section.drinks.length > 0)

    const otherDrinks = items.filter(
      (drink) => drink.category_id === null || !knownCategoryIds.has(drink.category_id),
    )
    if (otherDrinks.length > 0) {
      sections.push({ id: null, name: 'Other', drinks: otherDrinks })
    }
    if (sections.length > 0) {
      groups.push({ kind, label: itemKindLabel(kind, true), sections })
    }
  }
  return groups
}

function GuestMenu({ slug, tableToken }: { slug?: string; tableToken?: string }) {
  const tableMode = Boolean(tableToken)
  const menuUrl = tableMode
    ? `/api/bars/_tables/${encodeURIComponent(tableToken ?? '')}`
    : `/api/bars/${encodeURIComponent(slug ?? '')}`
  const [state, setState] = useState<MenuState>({ status: 'loading' })
  const [loadAttempt, setLoadAttempt] = useState(0)
  usePageTitle(
    state.status === 'loading'
      ? 'Loading menu'
      : state.status === 'not-found'
        ? 'Restaurant not found'
        : state.status === 'table-unavailable'
          ? 'Table unavailable'
          : state.status === 'error'
            ? 'Could not load menu'
            : `${state.menu.bar.name} menu`,
  )
  const [cart, setCart] = useState<Record<string, CartLine>>({})
  const [cartOpen, setCartOpen] = useState(false)
  const [cartAnnouncement, setCartAnnouncement] = useState('')
  const [guestName, setGuestName] = useState('')
  const [orderNote, setOrderNote] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [error, setError] = useState('')
  const [placedOrder, setPlacedOrder] = useState<PlacedOrder | null>(null)
  const [reorderNotice, setReorderNotice] = useState('')
  const [searchParams, setSearchParams] = useSearchParams()
  const reorderId = searchParams.get('reorder')
  const trackedMenuSlug = useRef<string | null>(null)
  const reorderHandled = useRef<string | null>(null)
  const mountedRef = useRef(true)
  const cartButtonRef = useRef<HTMLButtonElement | null>(null)
  const cartDialogRef = useModalDialog(cartOpen, closeCart, cartButtonRef)

  useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])

  useEffect(() => {
    if (state.status !== 'ready' || !reorderId) return
    const key = `${tableToken ?? slug ?? ''}:${reorderId}`
    if (reorderHandled.current === key) return
    reorderHandled.current = key

    const menu = state.menu
    const menuSlug = menu.bar.slug || slug || ''
    const requestedReorderId = reorderId
    function clearReorderParam() {
      setSearchParams(
        (current) => {
          const next = new URLSearchParams(current)
          next.delete('reorder')
          return next
        },
        { replace: true },
      )
    }

    function failReorder() {
      if (!mountedRef.current) return
      setReorderNotice('Could not load that order.')
      clearReorderParam()
    }

    async function loadReorder() {
      try {
        const token = getGuestToken()
        const orderUrl = tableToken
          ? `/api/bars/_tables/${encodeURIComponent(tableToken)}/orders/${encodeURIComponent(requestedReorderId)}?guest_token=${encodeURIComponent(token)}`
          : `/api/bars/${encodeURIComponent(menuSlug)}/orders/${encodeURIComponent(requestedReorderId)}?guest_token=${encodeURIComponent(token)}`
        const res = await fetch(orderUrl)
        if (!res.ok) {
          failReorder()
          return
        }
        let order: ReorderOrder | null
        try {
          order = parseReorderOrder(await res.json())
        } catch {
          failReorder()
          return
        }
        if (order === null) {
          failReorder()
          return
        }
        if (!mountedRef.current) return
        const { cart: prefill, skipped } = buildReorderCart(order, menu)
        setReorderNotice(
          skipped.length > 0 ? `Unavailable items skipped: ${skipped.join(', ')}` : '',
        )
        if (Object.keys(prefill).length > 0) {
          setCart(prefill)
          setError('')
          setCartOpen(true)
          trackFunnelEvent('cart_opened', menuSlug)
        }
        clearReorderParam()
      } catch {
        failReorder()
      }
    }

    void loadReorder()
  }, [state, reorderId, slug, tableToken, setSearchParams])

  useEffect(() => {
    let cancelled = false

    async function load() {
      try {
        const res = await fetch(menuUrl)
        if (cancelled) return
        if (tableMode) {
          if (res.status === 404 || res.status === 410) {
            setState({ status: 'table-unavailable' })
            return
          }
        } else if (res.status === 404) {
          setState({ status: 'not-found' })
          return
        }
        if (!res.ok) {
          setState({ status: 'error' })
          return
        }
        const menu = (await res.json()) as Menu
        if (tableMode && (!menu.table || typeof menu.table.label !== 'string')) {
          setState({ status: 'table-unavailable' })
          return
        }
        if (!cancelled) {
          const menuSlug = menu.bar?.slug || slug || ''
          if (trackedMenuSlug.current !== menuSlug) {
            trackedMenuSlug.current = menuSlug
            trackFunnelEvent('menu_viewed', menuSlug)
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
  }, [menuUrl, tableMode, slug, loadAttempt])

  if (state.status === 'loading') {
    return (
      <main className="menu">
        <p className="menu-status">Loading menu…</p>
      </main>
    )
  }
  if (state.status === 'table-unavailable') {
    return (
      <main className="menu-error">
        <h1>Table unavailable</h1>
        <p>
          This table link is invalid or no longer active. Scan the QR code on your table
          again, or use <Link to="/">Back to Opentap</Link>.
        </p>
      </main>
    )
  }
  if (state.status === 'not-found') {
    return (
      <main className="menu-error">
        <h1>Restaurant not found</h1>
        <p>
          We couldn&apos;t find a restaurant at this link. Check the link for typos, or use{' '}
          <Link to="/">Back to Opentap</Link>.
        </p>
        <GuestEntryForm initialValue={`/b/${slug ?? ''}`} />
      </main>
    )
  }
  if (state.status === 'error') {
    return (
      <main className="menu-error">
        <h1>Could not load menu</h1>
        <p>
          Something went wrong while loading this menu. Please try again later, or{' '}
          <Link to="/">Back to Opentap</Link>.
        </p>
        <button
          type="button"
          onClick={() => {
            setState({ status: 'loading' })
            setLoadAttempt((n) => n + 1)
          }}
        >
          Retry
        </button>
      </main>
    )
  }

  const { menu } = state
  const menuSlug = menu.bar.slug || slug || ''
  const ordersPath = tableMode
    ? `/t/${encodeURIComponent(tableToken ?? '')}/orders`
    : `/b/${encodeURIComponent(menuSlug)}/orders`
  const orderEndpoint = tableMode
    ? `/api/bars/_tables/${encodeURIComponent(tableToken ?? '')}/orders`
    : `/api/bars/${encodeURIComponent(menuSlug)}/orders`
  const moneyMode = normalizeMoneyMode(menu.bar.price_exponent_mode)
  const kindGroups = groupDrinks(menu)
  const drinksById = new Map(menu.drinks.map((drink) => [drink.id, drink]))
  const cartLines = Object.entries(cart)
    .map(([drinkId, line]) => {
      const drink = drinksById.get(drinkId)
      return drink ? { drink, ...line } : null
    })
    .filter((line): line is { drink: Drink } & CartLine => line !== null)
  const cartCount = cartLines.reduce((sum, line) => sum + line.quantity, 0)
  const cartTotalCents = cartLines.reduce(
    (sum, line) => sum + line.drink.price_cents * line.quantity,
    0,
  )

  function cartAnnouncementSummary(nextCart: Record<string, CartLine>): string {
    let itemCount = 0
    let totalCents = 0
    for (const [drinkId, line] of Object.entries(nextCart)) {
      const drink = drinksById.get(drinkId)
      if (!drink) continue
      itemCount += line.quantity
      totalCents += drink.price_cents * line.quantity
    }
    return `${itemCount} ${itemCount === 1 ? 'item' : 'items'}, ${formatMoney(totalCents, menu.bar.currency, { mode: moneyMode })}`
  }

  function addDrink(drinkId: string) {
    const drink = drinksById.get(drinkId)
    setPlacedOrder(null)
    const existing = cart[drinkId]
    const nextQuantity = Math.min((existing?.quantity ?? 0) + 1, 99)
    const nextCart = {
      ...cart,
      [drinkId]: {
        quantity: nextQuantity,
        note: existing?.note ?? '',
      },
    }
    setCart(nextCart)
    if (drink) {
      setCartAnnouncement(
        existing?.quantity === 99
          ? `${drink.name} quantity 99. Cart: ${cartAnnouncementSummary(nextCart)}.`
          : `${drink.name} added. Cart: ${cartAnnouncementSummary(nextCart)}.`,
      )
    }
  }

  function changeQuantity(drinkId: string, delta: number) {
    const drink = drinksById.get(drinkId)
    const existing = cart[drinkId]
    if (!existing) return
    const next = existing.quantity + delta
    if (next <= 0) {
      const nextCart = { ...cart }
      delete nextCart[drinkId]
      setCart(nextCart)
      const isEmpty = Object.keys(nextCart).length === 0
      if (isEmpty) {
        setCartOpen(false)
      }
      if (drink) {
        setCartAnnouncement(
          isEmpty
            ? `${drink.name} removed. Cart is empty.`
            : `${drink.name} removed. Cart: ${cartAnnouncementSummary(nextCart)}.`,
        )
      }
      return
    }
    const nextQuantity = Math.min(next, 99)
    const nextCart = {
      ...cart,
      [drinkId]: { ...existing, quantity: nextQuantity },
    }
    setCart(nextCart)
    if (drink) {
      setCartAnnouncement(
        `${drink.name} quantity ${nextQuantity}. Cart: ${cartAnnouncementSummary(nextCart)}.`,
      )
    }
  }

  function changeNote(drinkId: string, note: string) {
    setCart((current) => {
      const existing = current[drinkId]
      if (!existing) return current
      return { ...current, [drinkId]: { ...existing, note } }
    })
  }

  function openCart() {
    setError('')
    setCartOpen(true)
    trackFunnelEvent('cart_opened', menuSlug)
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
      const res = await fetch(orderEndpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          guest_token: getGuestToken(),
          guest_name: guestName.trim(),
          note: orderNote.trim(),
          items: cartLines.map(({ drink, quantity, note }) => ({
            drink_id: drink.id,
            quantity,
            note: note.trim(),
          })),
        }),
      })
      if (res.status === 201) {
        const order = parsePlacedOrder(await res.json())
        trackFunnelEvent('order_placed', menuSlug)
        setCart({})
        setCartAnnouncement('')
        setGuestName('')
        setOrderNote('')
        setCartOpen(false)
        setPlacedOrder(order)
        return
      }
      let detail = 'Could not place order'
      let unavailableIds: string[] = []
      try {
        const body = (await res.json()) as {
          detail?: unknown
          unavailable_drink_ids?: unknown
        }
        if (typeof body.detail === 'string') {
          detail = body.detail
        }
        if (res.status === 409) {
          unavailableIds = parseUnavailableDrinkIds(body.unavailable_drink_ids)
        }
      } catch {
        // Ignore non-JSON error bodies and keep the fallback message.
      }
      if (res.status === 409 && unavailableIds.length > 0) {
        const removedIds = new Set(unavailableIds)
        setCart((current) => {
          const next = { ...current }
          for (const drinkId of removedIds) {
            delete next[drinkId]
          }
          return next
        })
        setError(`${detail}. Removed from cart.`)
        try {
          const menuRes = await fetch(menuUrl)
          if (menuRes.ok) {
            const refreshedMenu = (await menuRes.json()) as Menu
            if (mountedRef.current) {
              setState({ status: 'ready', menu: refreshedMenu })
            }
          }
        } catch {
          // Best-effort refresh: keep the current menu, removal, and alert.
        }
        return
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
      <p
        className="cart-live-region"
        role="status"
        aria-live="polite"
        aria-atomic="true"
        aria-label="Cart updates"
      >
        {cartAnnouncement}
      </p>
      <header className="menu-header">
        <h1>{menu.bar.name}</h1>
        {menu.table && <p className="menu-table">Table {menu.table.label}</p>}
        {menu.bar.tagline && <p className="menu-tagline">{menu.bar.tagline}</p>}
        <div className="feedback-header-group">
          <Link to={ordersPath} className="menu-orders-link">
            My orders
          </Link>
          <FeedbackForm endpoint={`/api/bars/${encodeURIComponent(menuSlug)}/feedback`} />
        </div>
      </header>

      {reorderNotice && !cartOpen && (
        <p className="reorder-notice" role="status">
          {reorderNotice}
        </p>
      )}

      {placedOrder && (
        <section className="order-success" role="status" aria-label="Order confirmation">
          <h2>Order placed</h2>
          {placedOrder.table_label && (
            <p className="order-success-table">Table {placedOrder.table_label}</p>
          )}
          <p>Status: {statusLabel(placedOrder.status)}</p>
          <p>
            Total:{' '}
            {formatMoney(
              placedOrder.total_cents,
              placedOrder.currency || menu.bar.currency,
              { mode: placedOrder.price_exponent_mode },
            )}
          </p>
          {menu.bar.payments_enabled && placedOrder.payment_status && (
            <p className="order-success-payment">
              {paymentStatusLabel(placedOrder.payment_status)}
            </p>
          )}
          {placedOrder.guest_name && (
            <p className="order-success-guest">Guest: {placedOrder.guest_name}</p>
          )}
          {placedOrder.items.length > 0 && (
            <ul className="order-success-items">
              {placedOrder.items.map((item, index) => (
                <li key={`${item.drink_name}-${index}`} className="order-success-item">
                  <span>
                    {item.quantity} × {item.drink_name}
                  </span>
                  {item.note && (
                    <p className="order-success-item-note">Note: {item.note}</p>
                  )}
                </li>
              ))}
            </ul>
          )}
          {placedOrder.note && <p className="order-success-note">Note: {placedOrder.note}</p>}
          <div className="order-success-actions">
            <Link to={ordersPath} className="order-success-primary">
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

      {kindGroups.length === 0 ? (
        <p className="menu-empty">No menu items yet — check back soon.</p>
      ) : (
        <div className="menu-sections">
          {kindGroups.map((group) => (
            <section
              key={group.kind}
              className={`menu-kind menu-kind-${group.kind}`}
              aria-labelledby={`menu-kind-${group.kind}`}
            >
              <h2 id={`menu-kind-${group.kind}`} className="menu-kind-heading">
                {group.label}
              </h2>
              <div className="menu-kind-grid">
                {group.sections.map((section) => (
                  <section key={section.id ?? 'other'} className="menu-section">
                    <h3 className="menu-category">{section.name}</h3>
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
                            {formatMoney(drink.price_cents, menu.bar.currency, {
                              mode: moneyMode,
                            })}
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
            </section>
          ))}
        </div>
      )}

      {cartOpen && (
        <div className="cart-overlay">
          <div
            ref={cartDialogRef}
            className="cart-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="cart-heading"
            tabIndex={-1}
          >
            <div className="cart-dialog-header">
              <h2 id="cart-heading">Your cart</h2>
              <button type="button" className="cart-close" onClick={closeCart}>
                Close
              </button>
            </div>
            {reorderNotice && (
              <p className="reorder-notice" role="status">
                {reorderNotice}
              </p>
            )}
            <div className="cart-dialog-body">
              <ul className="cart-lines">
                {cartLines.map(({ drink, quantity, note }) => (
                  <li key={drink.id} className="cart-line">
                    <div className="cart-line-row">
                      <div className="cart-line-info">
                        <span className="cart-line-name">{drink.name}</span>
                        <span className="cart-line-price">
                          {formatMoney(drink.price_cents * quantity, menu.bar.currency, {
                            mode: moneyMode,
                          })}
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
                    </div>
                    <div className="cart-line-note">
                      <label htmlFor={`cart-item-note-${drink.id}`}>
                        Note for {drink.name} (optional)
                      </label>
                      <input
                        id={`cart-item-note-${drink.id}`}
                        type="text"
                        maxLength={200}
                        value={note}
                        onChange={(event) => changeNote(drink.id, event.target.value)}
                      />
                    </div>
                  </li>
                ))}
              </ul>
              <div className="cart-total-row">
                <span>Total</span>
                <span className="cart-total">
                  {formatMoney(cartTotalCents, menu.bar.currency, { mode: moneyMode })}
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
              disabled={submitting || cartLines.length === 0}
            >
              {submitting ? 'Placing order…' : 'Place order'}
            </button>
          </div>
        </div>
      )}

      {kindGroups.length > 0 && (
        <div className="cart-bar">
          <button
            ref={cartButtonRef}
            type="button"
            className="cart-button"
            disabled={cartCount === 0}
            onClick={openCart}
          >
            {cartCount === 0 ? 'Cart' : `Cart (${cartCount})`}
          </button>
        </div>
      )}
    </main>
  )
}

export default GuestMenu
