import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { usePageTitle } from '../usePageTitle'
import FeedbackForm from '../FeedbackForm'
import { formatMoney, formatMoneyAmount, normalizeMoneyMode } from '../money'
import type { MoneyMode } from '../money'
import './StaffQueuePage.css'

type Bar = {
  slug: string
  name: string
  currency: string
  price_exponent_mode?: MoneyMode | null
}

type OrderItem = {
  id: string
  drink_id: string | null
  drink_name: string
  unit_price_cents: number
  quantity: number
  note: string
}

type Order = {
  id: string
  guest_name: string
  status: string
  payment_status: string
  total_cents: number
  currency?: string | null
  price_exponent_mode?: MoneyMode | null
  note: string
  created_at: string
  updated_at: string
  items: OrderItem[]
  table_id?: string | null
  table_label?: string | null
  table_number?: string | null
}

type OrdersResponse = {
  orders: Order[]
}

type StaffTableSession = {
  id: string
  status: string
  opened_at: string
}

type StaffTable = {
  id: string
  label: string
  number: string | null
  is_active: boolean
  active_order_count: number
  session: StaffTableSession | null
}

type TablesResponse = {
  tables: StaffTable[]
}

type QueueState =
  | { kind: 'loading' }
  | { kind: 'signed-out' }
  | { kind: 'error' }
  | {
      kind: 'ready'
      barSlug: string
      barName: string
      currency: string
      priceExponentMode: MoneyMode
      role: string
      orders: Order[]
    }

type MenuCategory = {
  id: string
  name: string
  sort_order: number
}

type MenuDrink = {
  id: string
  category_id: string | null
  name: string
  price_cents: number
  is_available: boolean
  sort_order: number
}

type BarMenu = {
  bar?: Bar
  categories: MenuCategory[]
  drinks: MenuDrink[]
}

type MenuState =
  | { kind: 'loading' }
  | { kind: 'error' }
  | { kind: 'ready'; menu: BarMenu }

type DrinkSection = { id: string | null; name: string; drinks: MenuDrink[] }

type Action = { label: string; target: string }

const POLL_MS = 3000
const LOAD_TIMEOUT_MS = 10_000

const ACTIONS: Record<string, Action[]> = {
  pending: [
    { label: 'Accept', target: 'accepted' },
    { label: 'Cancel', target: 'cancelled' },
  ],
  accepted: [
    { label: 'Start preparing', target: 'preparing' },
    { label: 'Cancel', target: 'cancelled' },
  ],
  preparing: [
    { label: 'Mark ready', target: 'ready' },
    { label: 'Cancel', target: 'cancelled' },
  ],
  ready: [{ label: 'Mark served', target: 'served' }],
}

const TERMINAL_STATUSES = new Set(['served', 'cancelled'])

function formatTime(timestamp: string): string {
  const date = new Date(timestamp)
  return Number.isNaN(date.getTime()) ? timestamp : date.toLocaleString()
}

type OrderAccessibleName = { heading: string; headingDetail: string; labelSuffix: string }

function baseDisplayName(order: Order): string {
  return order.guest_name.trim() || 'Guest'
}

function tableDisplayName(table: {
  id: string
  label?: string | null
  number?: string | null
}): string {
  const label = (table.label ?? '').trim()
  if (label) return label
  const number = (table.number ?? '').trim()
  if (number) return `Table ${number}`
  return `Table ${table.id.slice(0, 6)}`
}

function orderTableLabel(order: Order): string {
  if (!order.table_id) return ''
  return tableDisplayName({
    id: order.table_id,
    label: order.table_label,
    number: order.table_number,
  })
}

function orderAccessibleNames(orders: Order[]): Map<string, OrderAccessibleName> {
  const baseCounts = new Map<string, number>()
  for (const order of orders) {
    const base = baseDisplayName(order)
    baseCounts.set(base, (baseCounts.get(base) ?? 0) + 1)
  }
  const timeCounts = new Map<string, number>()
  for (const order of orders) {
    const base = baseDisplayName(order)
    if ((baseCounts.get(base) ?? 0) < 2) continue
    const key = `${base}\u0000${formatTime(order.created_at)}`
    timeCounts.set(key, (timeCounts.get(key) ?? 0) + 1)
  }
  const names = new Map<string, OrderAccessibleName>()
  for (const order of orders) {
    const base = baseDisplayName(order)
    if ((baseCounts.get(base) ?? 0) < 2) {
      names.set(order.id, { heading: base, headingDetail: '', labelSuffix: base })
      continue
    }
    const time = formatTime(order.created_at)
    const key = `${base}\u0000${time}`
    const idSuffix = (timeCounts.get(key) ?? 0) > 1 ? ` #${order.id.slice(0, 6)}` : ''
    const detail = `placed ${time}${idSuffix}`
    names.set(order.id, {
      heading: base,
      headingDetail: detail,
      labelSuffix: `${base} ${detail}`,
    })
  }
  return names
}

function parseQuantity(raw: string): number {
  const trimmed = raw.trim()
  if (!/^\d+$/.test(trimmed)) return 0
  const quantity = Number(trimmed)
  return quantity >= 1 && quantity <= 99 ? quantity : 0
}

function groupAvailableDrinks(menu: BarMenu): DrinkSection[] {
  const available = menu.drinks.filter((drink) => drink.is_available)
  const knownCategoryIds = new Set(menu.categories.map((category) => category.id))
  const sections: DrinkSection[] = menu.categories
    .map((category) => ({
      id: category.id,
      name: category.name,
      drinks: available.filter((drink) => drink.category_id === category.id),
    }))
    .filter((section) => section.drinks.length > 0)

  const otherDrinks = available.filter(
    (drink) => drink.category_id === null || !knownCategoryIds.has(drink.category_id),
  )
  if (otherDrinks.length > 0) {
    sections.push({ id: null, name: 'Other', drinks: otherDrinks })
  }
  return sections
}

function WalkUpOrderForm({
  slug,
  currency,
  mode,
  onCreated,
  onUnauthorized,
  onSubmitStart,
}: {
  slug: string
  currency: string
  mode: MoneyMode
  onCreated: (created: Order | null) => Promise<void>
  onUnauthorized: () => void
  onSubmitStart: () => void
}) {
  const [menuState, setMenuState] = useState<MenuState>({ kind: 'loading' })
  const [menuAttempt, setMenuAttempt] = useState(0)
  const [quantities, setQuantities] = useState<Record<string, string>>({})
  const [itemNotes, setItemNotes] = useState<Record<string, string>>({})
  const [guestName, setGuestName] = useState('')
  const [orderNote, setOrderNote] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [submitError, setSubmitError] = useState('')
  const submittingRef = useRef(false)
  const aliveRef = useRef(true)

  useEffect(() => {
    let cancelled = false
    aliveRef.current = true

    async function loadMenu() {
      try {
        const res = await fetch(`/api/bars/${encodeURIComponent(slug)}`)
        if (cancelled) return
        if (!res.ok) {
          setMenuState({ kind: 'error' })
          return
        }
        const menu = (await res.json()) as BarMenu
        if (!cancelled) {
          setMenuState({ kind: 'ready', menu })
        }
      } catch {
        if (!cancelled) {
          setMenuState({ kind: 'error' })
        }
      }
    }

    void loadMenu()
    return () => {
      cancelled = true
      aliveRef.current = false
    }
  }, [slug, menuAttempt])

  if (menuState.kind === 'loading') {
    return (
      <section
        id="walkup-panel"
        className="walkup-form"
        aria-labelledby="walkup-heading"
      >
        <h2 id="walkup-heading">New walk-up order</h2>
        <p className="walkup-status">Loading menu…</p>
      </section>
    )
  }

  if (menuState.kind === 'error') {
    return (
      <section
        id="walkup-panel"
        className="walkup-form"
        aria-labelledby="walkup-heading"
      >
        <h2 id="walkup-heading">New walk-up order</h2>
        <div className="load-error">
          <p className="queue-alert" role="alert">
            Could not load menu
          </p>
          <button
            type="button"
            onClick={() => {
              setMenuState({ kind: 'loading' })
              setMenuAttempt((n) => n + 1)
            }}
          >
            Retry
          </button>
        </div>
      </section>
    )
  }

  const menuBar = menuState.menu.bar
  const effectiveCurrency = menuBar?.currency ?? currency
  const effectiveMode =
    menuBar?.price_exponent_mode != null
      ? normalizeMoneyMode(menuBar.price_exponent_mode)
      : mode
  const sections = groupAvailableDrinks(menuState.menu)
  const items = sections
    .flatMap((section) => section.drinks)
    .map((drink) => ({ drink, quantity: parseQuantity(quantities[drink.id] ?? '') }))
    .filter((item) => item.quantity > 0)
  const totalCents = items.reduce(
    (sum, item) => sum + item.drink.price_cents * item.quantity,
    0,
  )

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submittingRef.current || items.length === 0) return
    submittingRef.current = true
    setSubmitting(true)
    setSubmitError('')
    onSubmitStart()
    try {
      const res = await fetch('/api/staff/orders', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          guest_name: guestName.trim(),
          note: orderNote.trim(),
          items: items.map((item) => ({
            drink_id: item.drink.id,
            quantity: item.quantity,
            note: (itemNotes[item.drink.id] ?? '').trim(),
          })),
        }),
      })
      if (res.status === 401) {
        onUnauthorized()
        return
      }
      if (res.ok) {
        let created: Order | null = null
        try {
          const data = (await res.json()) as Partial<Order>
          if (data && typeof data === 'object' && typeof data.id === 'string') {
            created = data as Order
          }
        } catch {
          // Unreadable success body falls back to a generic confirmation.
        }
        await onCreated(created)
        return
      }
      let detail = ''
      try {
        const data = (await res.json()) as { detail?: unknown }
        if (typeof data.detail === 'string' && data.detail.trim() !== '') {
          detail = data.detail
        }
      } catch {
        // Non-JSON error body falls back to the generic message.
      }
      if (aliveRef.current) {
        setSubmitError(detail || 'Could not create order')
      }
    } catch {
      if (aliveRef.current) {
        setSubmitError('Could not create order')
      }
    } finally {
      submittingRef.current = false
      if (aliveRef.current) {
        setSubmitting(false)
      }
    }
  }

  return (
    <section id="walkup-panel" className="walkup-form" aria-labelledby="walkup-heading">
      <h2 id="walkup-heading">New walk-up order</h2>
      <form onSubmit={(event) => void handleSubmit(event)}>
        {sections.length === 0 && <p className="walkup-status">No drinks available</p>}
        {sections.map((section) => (
          <fieldset key={section.id ?? 'other'} className="walkup-group">
            <legend>{section.name}</legend>
            <ul className="walkup-drinks">
              {section.drinks.map((drink) => {
                const inputId = `walkup-qty-${drink.id}`
                const noteId = `walkup-note-${drink.id}`
                const quantity = parseQuantity(quantities[drink.id] ?? '')
                return (
                  <li key={drink.id} className="walkup-drink">
                    <div className="walkup-drink-row">
                      <span className="walkup-drink-name">{drink.name}</span>
                      <span className="walkup-drink-price">
                        {formatMoney(drink.price_cents, effectiveCurrency, {
                          mode: effectiveMode,
                        })}
                      </span>
                    </div>
                    <div className="walkup-qty-field">
                      <label htmlFor={inputId}>Quantity for {drink.name}</label>
                      <input
                        id={inputId}
                        type="number"
                        inputMode="numeric"
                        min={0}
                        max={99}
                        step={1}
                        value={quantities[drink.id] ?? ''}
                        onChange={(event) =>
                          setQuantities((current) => ({
                            ...current,
                            [drink.id]: event.target.value,
                          }))
                        }
                      />
                    </div>
                    {quantity >= 1 && (
                      <div className="walkup-qty-field">
                        <label htmlFor={noteId}>Note for {drink.name} (optional)</label>
                        <input
                          id={noteId}
                          type="text"
                          maxLength={200}
                          placeholder="e.g. no ice"
                          value={itemNotes[drink.id] ?? ''}
                          onChange={(event) =>
                            setItemNotes((current) => ({
                              ...current,
                              [drink.id]: event.target.value,
                            }))
                          }
                        />
                      </div>
                    )}
                  </li>
                )
              })}
            </ul>
          </fieldset>
        ))}
        <div className="walkup-field">
          <label htmlFor="walkup-guest-name">Guest name (optional)</label>
          <input
            id="walkup-guest-name"
            type="text"
            maxLength={100}
            value={guestName}
            onChange={(event) => setGuestName(event.target.value)}
          />
        </div>
        <div className="walkup-field">
          <label htmlFor="walkup-order-note">Order note (optional)</label>
          <textarea
            id="walkup-order-note"
            rows={2}
            maxLength={500}
            value={orderNote}
            onChange={(event) => setOrderNote(event.target.value)}
          />
        </div>
        <p className="walkup-total" aria-live="polite">
          Total:{' '}
          {items.length === 0
            ? formatMoneyAmount(0, effectiveCurrency, { mode: effectiveMode })
            : formatMoney(totalCents, effectiveCurrency, { mode: effectiveMode })}
        </p>
        {submitError && (
          <p className="queue-alert" role="alert">
            {submitError}
          </p>
        )}
        <button type="submit" className="walkup-submit" disabled={submitting || items.length === 0}>
          Submit order
        </button>
      </form>
    </section>
  )
}

export const path = '/staff/queue'

export default function StaffQueuePage() {
  const navigate = useNavigate()
  const [state, setState] = useState<QueueState>({ kind: 'loading' })
  const [loadAttempt, setLoadAttempt] = useState(0)
  usePageTitle(
    state.kind === 'loading'
      ? 'Checking sign-in'
      : state.kind === 'signed-out'
        ? 'Staff sign in required'
        : 'Order queue',
  )
  const [busyIds, setBusyIds] = useState<Set<string>>(new Set())
  const [actionError, setActionError] = useState<string | null>(null)
  const [tables, setTables] = useState<StaffTable[]>([])
  const [tableFilter, setTableFilter] = useState('all')
  const [closingTableId, setClosingTableId] = useState<string | null>(null)
  const [sessionNotice, setSessionNotice] = useState<string | null>(null)
  const [formOpen, setFormOpen] = useState(false)
  const [createdMessage, setCreatedMessage] = useState<string | null>(null)
  const [createdOrderId, setCreatedOrderId] = useState<string | null>(null)
  const createdOrderIdRef = useRef<string | null>(null)
  const [signingOut, setSigningOut] = useState(false)
  const revealedOrderRef = useRef<string | null>(null)
  const cardRefs = useRef(new Map<string, HTMLLIElement>())
  const refreshRef = useRef<
    (options?: { reconcileCreated?: boolean }) => Promise<boolean>
  >(async () => false)
  const busyRef = useRef<Set<string>>(new Set())
  const aliveRef = useRef(true)
  const intervalRef = useRef<ReturnType<typeof setInterval> | undefined>(undefined)
  const pollingStoppedRef = useRef(false)

  function stopPolling() {
    pollingStoppedRef.current = true
    if (intervalRef.current !== undefined) {
      clearInterval(intervalRef.current)
      intervalRef.current = undefined
    }
  }

  function handleUnauthorized() {
    stopPolling()
    setState({ kind: 'signed-out' })
  }

  async function fetchTables(signal?: AbortSignal) {
    try {
      const res = await fetch('/api/staff/tables', signal ? { signal } : undefined)
      if (!aliveRef.current) return
      if (res.status === 401) {
        handleUnauthorized()
        return
      }
      if (!res.ok) return
      const data = (await res.json()) as Partial<TablesResponse>
      if (!aliveRef.current) return
      if (Array.isArray(data.tables)) {
        setTables(data.tables)
      }
    } catch {
      // Table sessions are optional for legacy bars without tables configured.
    }
  }

  useEffect(() => {
    let cancelled = false
    aliveRef.current = true
    pollingStoppedRef.current = false
    const controller = new AbortController()
    let loadTimeoutId: ReturnType<typeof setTimeout> | undefined

    function clearLoadTimeout() {
      if (loadTimeoutId !== undefined) {
        clearTimeout(loadTimeoutId)
        loadTimeoutId = undefined
      }
    }

    async function refresh(options: { reconcileCreated?: boolean } = {}): Promise<boolean> {
      if (cancelled || pollingStoppedRef.current) return false
      const trackedAtStart =
        options.reconcileCreated === false ? null : createdOrderIdRef.current
      try {
        const res = await fetch('/api/staff/orders')
        if (cancelled || pollingStoppedRef.current) return false
        if (res.status === 401) {
          handleUnauthorized()
          return false
        }
        if (!res.ok) return false
        const data = (await res.json()) as OrdersResponse
        if (cancelled || pollingStoppedRef.current) return false
        setState((current) =>
          current.kind === 'ready' ? { ...current, orders: data.orders } : current,
        )
        if (
          trackedAtStart !== null &&
          createdOrderIdRef.current === trackedAtStart &&
          !data.orders.some((order) => order.id === trackedAtStart)
        ) {
          clearCreated()
        }
        return true
      } catch {
        // Keep the current queue on transient polling failures.
        return false
      }
    }
    refreshRef.current = refresh

    async function load() {
      loadTimeoutId = setTimeout(() => {
        loadTimeoutId = undefined
        controller.abort()
        if (!cancelled && !pollingStoppedRef.current) {
          setState({ kind: 'error' })
        }
      }, LOAD_TIMEOUT_MS)
      try {
        const meRes = await fetch('/api/staff/me', { signal: controller.signal })
        if (cancelled || pollingStoppedRef.current || controller.signal.aborted) return
        if (meRes.status === 401) {
          clearLoadTimeout()
          handleUnauthorized()
          return
        }
        if (!meRes.ok) {
          clearLoadTimeout()
          setState({ kind: 'error' })
          return
        }
        const me = (await meRes.json()) as { bar: Bar; role?: string }
        if (cancelled || pollingStoppedRef.current || controller.signal.aborted) return
        const ordersRes = await fetch('/api/staff/orders', { signal: controller.signal })
        if (cancelled || pollingStoppedRef.current || controller.signal.aborted) return
        if (ordersRes.status === 401) {
          clearLoadTimeout()
          handleUnauthorized()
          return
        }
        if (!ordersRes.ok) {
          clearLoadTimeout()
          setState({ kind: 'error' })
          return
        }
        const data = (await ordersRes.json()) as OrdersResponse
        if (cancelled || pollingStoppedRef.current || controller.signal.aborted) return
        clearLoadTimeout()
        setState({
          kind: 'ready',
          barSlug: me.bar.slug,
          barName: me.bar.name,
          currency: me.bar.currency,
          priceExponentMode: normalizeMoneyMode(me.bar.price_exponent_mode),
          role: me.role ?? 'bartender',
          orders: data.orders,
        })
        void fetchTables(controller.signal)
        intervalRef.current = setInterval(() => {
          void refresh()
        }, POLL_MS)
      } catch {
        clearLoadTimeout()
        if (!cancelled && !pollingStoppedRef.current && !controller.signal.aborted) {
          setState({ kind: 'error' })
        }
      }
    }

    void load()
    return () => {
      cancelled = true
      aliveRef.current = false
      clearLoadTimeout()
      controller.abort()
      if (intervalRef.current !== undefined) {
        clearInterval(intervalRef.current)
        intervalRef.current = undefined
      }
    }
  }, [loadAttempt])

  function clearCreated() {
    setCreatedMessage(null)
    setCreatedOrderId(null)
    createdOrderIdRef.current = null
    revealedOrderRef.current = null
  }

  async function handleCloseSession(table: StaffTable, name: string) {
    if (closingTableId !== null) return
    if (!window.confirm(`Close table session for ${name}?`)) return
    setActionError(null)
    setSessionNotice(null)
    setClosingTableId(table.id)
    try {
      const res = await fetch(
        `/api/staff/tables/${encodeURIComponent(table.id)}/close-session`,
        { method: 'POST' },
      )
      if (!aliveRef.current) return
      if (res.status === 401) {
        handleUnauthorized()
        return
      }
      if (!res.ok) {
        let detail = ''
        try {
          const data = (await res.json()) as { detail?: unknown }
          if (typeof data.detail === 'string' && data.detail.trim() !== '') {
            detail = data.detail
          }
        } catch {
          // Non-JSON error body falls back to the generic message.
        }
        if (aliveRef.current) setActionError(detail || 'Could not close table session')
        return
      }
      const data = (await res.json()) as { table?: StaffTable }
      if (!aliveRef.current) return
      if (data.table && typeof data.table.id === 'string') {
        const updated = data.table
        setTables((current) =>
          current.map((item) => (item.id === updated.id ? updated : item)),
        )
      }
      setSessionNotice(`Session closed for ${name}`)
    } catch {
      if (aliveRef.current) setActionError('Could not close table session')
    } finally {
      if (aliveRef.current) setClosingTableId(null)
    }
  }

  async function handleOrderCreated(created: Order | null) {
    setFormOpen(false)
    if (created) {
      const guestName = created.guest_name?.trim() || 'Guest'
      setCreatedMessage(`Order added for ${guestName}`)
      setCreatedOrderId(created.id)
      createdOrderIdRef.current = created.id
    } else {
      setCreatedMessage('Order added')
      setCreatedOrderId(null)
      createdOrderIdRef.current = null
    }
    await refreshRef.current({ reconcileCreated: false })
  }

  useEffect(() => {
    if (!createdOrderId || state.kind !== 'ready') return
    if (revealedOrderRef.current === createdOrderId) return
    const card = cardRefs.current.get(createdOrderId)
    if (!card) return
    revealedOrderRef.current = createdOrderId
    if (typeof card.scrollIntoView === 'function') {
      card.scrollIntoView({ block: 'center' })
    }
    const heading = card.querySelector('h2')
    heading?.focus({ preventScroll: true })
  }, [state, createdOrderId])

  async function handleSignOut() {
    if (signingOut) return
    setSigningOut(true)
    const isAdmin = state.kind === 'ready' && state.role === 'admin'
    try {
      if (isAdmin) {
        await fetch('/api/auth/logout', { method: 'POST' })
      } else {
        await fetch('/api/staff/session', { method: 'DELETE' })
      }
    } catch {
      // Return to sign-in even if the request could not complete.
    }
    navigate(isAdmin ? '/login' : '/staff', { replace: true })
  }

  function setBusy(orderId: string, busy: boolean) {
    if (busy) {
      busyRef.current.add(orderId)
    } else {
      busyRef.current.delete(orderId)
    }
    setBusyIds(new Set(busyRef.current))
  }

  async function updateStatus(orderId: string, target: string, label: string) {
    if (busyRef.current.has(orderId)) return
    if (target === 'cancelled' && !window.confirm(`Cancel order for ${label}?`)) return
    setActionError(null)
    setBusy(orderId, true)
    try {
      const res = await fetch(`/api/staff/orders/${encodeURIComponent(orderId)}`, {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ status: target }),
      })
      if (!aliveRef.current) return
      if (res.status === 401) {
        handleUnauthorized()
        return
      }
      if (res.status === 409) {
        setActionError('Order changed — refreshing')
        if (await refreshRef.current()) {
          if (aliveRef.current) setActionError(null)
        }
        return
      }
      if (!res.ok) {
        setActionError('Could not update order')
        return
      }
      const updated = (await res.json()) as Order
      if (!aliveRef.current) return
      if (updated.id === createdOrderId || TERMINAL_STATUSES.has(updated.status)) {
        clearCreated()
      }
      setState((current) => {
        if (current.kind !== 'ready') return current
        const orders = TERMINAL_STATUSES.has(updated.status)
          ? current.orders.filter((order) => order.id !== updated.id)
          : current.orders.map((order) => (order.id === updated.id ? updated : order))
        return { ...current, orders }
      })
      await refreshRef.current()
    } catch {
      if (aliveRef.current) {
        setActionError('Could not update order')
      }
    } finally {
      setBusy(orderId, false)
    }
  }

  if (state.kind === 'loading') {
    return (
      <main className="staff-queue">
        <header className="queue-header">
          <div className="queue-header-text">
            <h1>Checking sign-in…</h1>
          </div>
          <div className="queue-header-actions">
            <Link to="/staff" className="queue-menu-link">
              Staff sign in
            </Link>
          </div>
        </header>
        <p className="queue-status-text">Loading queue…</p>
      </main>
    )
  }
  if (state.kind === 'signed-out') {
    return (
      <main className="staff-queue">
        <header className="queue-header">
          <div className="queue-header-text">
            <h1>Staff sign in required</h1>
          </div>
        </header>
        <p className="queue-alert" role="alert">
          Not signed in
        </p>
        <Link to="/staff">Staff sign in</Link>
      </main>
    )
  }
  if (state.kind === 'error') {
    return (
      <main className="staff-queue">
        <header className="queue-header">
          <div className="queue-header-text">
            <h1>Order queue</h1>
          </div>
        </header>
        <div className="load-error">
          <p className="queue-alert" role="alert">
            Could not load queue
          </p>
          <button
            type="button"
            onClick={() => {
              setState({ kind: 'loading' })
              setLoadAttempt((n) => n + 1)
            }}
          >
            Retry
          </button>
        </div>
      </main>
    )
  }

  const orderTableCounts = new Map<string, number>()
  for (const order of state.orders) {
    if (order.table_id) {
      orderTableCounts.set(order.table_id, (orderTableCounts.get(order.table_id) ?? 0) + 1)
    }
  }
  const tableOptions = new Map<string, string>()
  for (const table of tables) {
    tableOptions.set(table.id, tableDisplayName(table))
  }
  for (const order of state.orders) {
    if (order.table_id && !tableOptions.has(order.table_id)) {
      tableOptions.set(order.table_id, orderTableLabel(order))
    }
  }
  const visibleOrders =
    tableFilter === 'all'
      ? state.orders
      : tableFilter === 'unassigned'
        ? state.orders.filter((order) => !order.table_id)
        : state.orders.filter((order) => order.table_id === tableFilter)
  const orderNames = orderAccessibleNames(visibleOrders)

  return (
    <main className="staff-queue">
      <header className="queue-header">
        <div className="queue-header-text">
          <h1>Order queue</h1>
          {state.barName && <p className="queue-bar-name">{state.barName}</p>}
        </div>
        <div className="queue-header-actions">
          {state.role === 'admin' && (
            <Link to="/admin" className="queue-menu-link">
              Back to admin
            </Link>
          )}
          <Link to="/staff/menu" className="queue-menu-link">
            Menu
          </Link>
          <button
            type="button"
            className="walkup-toggle"
            aria-expanded={formOpen}
            aria-controls="walkup-panel"
            onClick={() => {
              if (!formOpen) clearCreated()
              setFormOpen((open) => !open)
            }}
          >
            New walk-up order
          </button>
          <FeedbackForm endpoint="/api/staff/feedback" />
          <button
            type="button"
            className="sign-out-button"
            disabled={signingOut}
            onClick={() => void handleSignOut()}
          >
            Sign out
          </button>
        </div>
      </header>
      {formOpen && (
        <WalkUpOrderForm
          slug={state.barSlug}
          currency={state.currency}
          mode={state.priceExponentMode}
          onCreated={handleOrderCreated}
          onUnauthorized={handleUnauthorized}
          onSubmitStart={clearCreated}
        />
      )}
      {createdMessage && (
        <p className="queue-status-message" role="status">
          {createdMessage}
        </p>
      )}
      {sessionNotice && (
        <p className="queue-status-message" role="status">
          {sessionNotice}
        </p>
      )}
      {actionError && (
        <p className="queue-alert" role="alert">
          {actionError}
        </p>
      )}
      {tableOptions.size > 0 && (
        <div className="queue-filter">
          <label htmlFor="table-filter">Filter by table</label>
          <select
            id="table-filter"
            value={tableFilter}
            onChange={(event) => setTableFilter(event.target.value)}
          >
            <option value="all">All orders</option>
            <option value="unassigned">Walk-up / unassigned</option>
            {Array.from(tableOptions, ([id, label]) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </div>
      )}
      {tables.length > 0 && (
        <section className="table-sessions" aria-labelledby="table-sessions-heading">
          <h2 id="table-sessions-heading">Table sessions</h2>
          <ul className="table-session-list">
            {tables.map((table) => {
              const name = tableDisplayName(table)
              const activeCount = orderTableCounts.get(table.id) ?? 0
              const busy = closingTableId === table.id
              const closable = Boolean(table.session) && activeCount === 0 && !busy
              return (
                <li key={table.id} className="table-session-row">
                  <div className="table-session-info">
                    <span className="table-session-name">{name}</span>
                    <span className="table-session-meta">
                      {table.session ? 'Session open' : 'No open session'}
                      {activeCount > 0 ? ` · ${activeCount} active` : ''}
                    </span>
                  </div>
                  <button
                    type="button"
                    className="table-session-close"
                    aria-label={`Close session for ${name}`}
                    disabled={!closable}
                    onClick={() => void handleCloseSession(table, name)}
                  >
                    Close session
                  </button>
                </li>
              )
            })}
          </ul>
        </section>
      )}
      {visibleOrders.length === 0 ? (
        <p className="queue-empty">No active orders</p>
      ) : (
        <ul className="queue-list">
          {visibleOrders.map((order) => {
            const actions = ACTIONS[order.status] ?? []
            const busy = busyIds.has(order.id)
            const isNew = order.id === createdOrderId
            const orderCurrency = order.currency || state.currency
            const orderMode = normalizeMoneyMode(order.price_exponent_mode)
            const names = orderNames.get(order.id) ?? {
              heading: baseDisplayName(order),
              headingDetail: '',
              labelSuffix: baseDisplayName(order),
            }
            return (
              <li
                key={order.id}
                ref={(element) => {
                  if (element) cardRefs.current.set(order.id, element)
                  else cardRefs.current.delete(order.id)
                }}
                className={isNew ? 'queue-card queue-card-new' : 'queue-card'}
                data-new={isNew ? 'true' : undefined}
              >
                <div className="queue-card-header">
                  <div>
                    <span
                      className={
                        order.table_id
                          ? 'queue-table-label'
                          : 'queue-table-label queue-table-label-walkup'
                      }
                    >
                      {order.table_id ? orderTableLabel(order) : 'Walk-up'}
                    </span>
                    <h2 tabIndex={-1}>
                      {names.heading}
                      {names.headingDetail && (
                        <>
                          {' '}
                          <span className="visually-hidden">{names.headingDetail}</span>
                        </>
                      )}
                    </h2>
                    <time
                      dateTime={order.created_at}
                      aria-hidden={names.headingDetail ? 'true' : undefined}
                    >
                      {formatTime(order.created_at)}
                    </time>
                  </div>
                  <span className="queue-status" data-status={order.status}>
                    {order.status}
                  </span>
                </div>
                {order.items.length > 0 && (
                  <ul className="queue-items">
                    {order.items.map((item) => (
                      <li key={item.id} className="queue-item">
                        <span>
                          {item.quantity} × {item.drink_name}
                        </span>
                        {item.note && (
                          <span className="queue-item-note">Note: {item.note}</span>
                        )}
                      </li>
                    ))}
                  </ul>
                )}
                {order.note && <p className="queue-note">Note: {order.note}</p>}
                <p className="queue-total">
                  Total: {formatMoney(order.total_cents, orderCurrency, { mode: orderMode })}
                </p>
                {actions.length > 0 && (
                  <div className="queue-actions">
                    {actions.map((action) => (
                      <button
                        key={action.target}
                        type="button"
                        aria-label={`${action.label} order for ${names.labelSuffix}`}
                        className={action.target === 'cancelled' ? 'queue-cancel' : undefined}
                        disabled={busy}
                        onClick={() =>
                          void updateStatus(order.id, action.target, names.labelSuffix)
                        }
                      >
                        {action.label}
                      </button>
                    ))}
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      )}
    </main>
  )
}
