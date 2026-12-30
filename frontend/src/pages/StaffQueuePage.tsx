import { useEffect, useId, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useModalDialog } from '../useModalDialog'
import { usePageTitle } from '../usePageTitle'
import PayLink from '../PayLink'
import FeedbackForm from '../FeedbackForm'
import { itemKind, itemKindLabel } from '../menuItemKind'
import type { ItemKind } from '../menuItemKind'
import StaffSignInRequired from '../StaffSignInRequired'
import {
  formatMoney,
  formatMoneyAmount,
  normalizeMoneyMode,
  paymentStateLabel,
  paymentStatusLabel,
} from '../money'
import type { MoneyMode } from '../money'
import './StaffQueuePage.css'

type Bar = {
  slug: string
  name: string
  currency: string
  payments_enabled?: boolean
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
  table_id?: string | null
  table_label?: string | null
  payment_state?: string | null
  checkout_url?: string | null
  expires_at?: string | null
  note: string
  created_at: string
  updated_at: string
  items: OrderItem[]
}

type OrdersResponse = {
  orders: Order[]
}

type LocalOrderDraft = {
  guest_name: string
  note: string
  items: { drink_id: string; quantity: number; note: string }[]
}

type PendingLocalOrder = {
  draft: LocalOrderDraft
  submittedAt: number
  matchedOrderIds: string[]
  postSettled: boolean
  postSettledChecksRemaining: number
}

type StaffTable = {
  id: string
  label: string
  is_active: boolean
  session_epoch: number
  session_closed_at?: string | null
  active_order_count?: number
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
      paymentsEnabled: boolean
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
  kind?: ItemKind | null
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
const SESSION_CHANGED_DETAIL = 'Table session changed — refresh and retry'
const ACTIVE_ORDERS_DETAIL = 'Table has active orders'
const STALE_ORDER_MS = 2 * 60 * 60 * 1000
const HOUR_MS = 60 * 60 * 1000
const DAY_MS = 24 * HOUR_MS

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
const VOIDABLE_UNPAID_STATUSES = new Set(['pending', 'accepted', 'preparing'])

async function readErrorDetail(res: Response): Promise<string> {
  try {
    const body = (await res.json()) as { detail?: unknown }
    if (typeof body.detail === 'string' && body.detail.trim() !== '') {
      return body.detail
    }
  } catch {
    // Non-JSON error body falls back to the generic message.
  }
  return ''
}

function formatTime(timestamp: string): string {
  const date = new Date(timestamp)
  return Number.isNaN(date.getTime()) ? timestamp : date.toLocaleString()
}

function staleOrderAgeMs(order: Order, now: number): number | null {
  if (TERMINAL_STATUSES.has(order.status)) return null
  const createdAt = Date.parse(order.created_at)
  if (Number.isNaN(createdAt)) return null
  const ageMs = now - createdAt
  return ageMs >= STALE_ORDER_MS ? ageMs : null
}

function formatStaleAge(ageMs: number): string {
  if (ageMs >= DAY_MS) return `${Math.floor(ageMs / DAY_MS)}d old`
  return `${Math.max(2, Math.floor(ageMs / HOUR_MS))}h old`
}

type OrderAccessibleName = { heading: string; headingDetail: string; labelSuffix: string }

function baseDisplayName(order: Order): string {
  return order.guest_name.trim() || 'Guest'
}

function orderMatchesDraft(order: Order, draft: LocalOrderDraft): boolean {
  if (order.guest_name.trim() !== draft.guest_name.trim()) return false
  if (order.note.trim() !== draft.note.trim()) return false
  if (order.items.length !== draft.items.length) return false
  return draft.items.every((item, index) => {
    const created = order.items[index]
    return (
      created !== undefined &&
      created.drink_id === item.drink_id &&
      created.quantity === item.quantity &&
      created.note.trim() === item.note.trim()
    )
  })
}

function selectLocalPendingOrderId(
  pending: PendingLocalOrder,
  ordersById: Map<string, Order>,
): string | null {
  const candidates = pending.matchedOrderIds
    .map((id, index) => ({ id, index, order: ordersById.get(id) }))
    .filter(
      (candidate): candidate is { id: string; index: number; order: Order } =>
        candidate.order !== undefined,
    )
  if (candidates.length === 0) return null
  if (candidates.length === 1) return candidates[0].id
  const createdAt = (order: Order) => {
    const parsed = Date.parse(order.created_at)
    return Number.isNaN(parsed) ? Number.POSITIVE_INFINITY : parsed
  }
  // Server timestamps have second precision; compare at that precision so a local order
  // created in the same second as submission still counts as at/after submission.
  const submittedAt = Math.floor(pending.submittedAt / 1000) * 1000
  const sorted = [...candidates].sort(
    (a, b) =>
      createdAt(a.order) - createdAt(b.order) ||
      a.index - b.index,
  )
  // Prefer the earliest matching order created at/after submission; fall back to the
  // earliest timestamp when client/server clocks differ or timestamps are unparseable.
  // Ties keep the queue's server order rather than random order IDs.
  return (
    sorted.find(
      (candidate) =>
        Number.isFinite(createdAt(candidate.order)) &&
        createdAt(candidate.order) >= submittedAt,
    ) ?? sorted[0]
  ).id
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

function mergeTableOptions(
  tables: StaffTable[],
  orders: Order[],
): { id: string; label: string }[] {
  const byId = new Map<string, string>()
  for (const table of tables) byId.set(table.id, table.label)
  for (const order of orders) {
    if (order.table_id && order.table_label) byId.set(order.table_id, order.table_label)
  }
  return Array.from(byId, ([id, label]) => ({ id, label })).sort((a, b) =>
    a.label.localeCompare(b.label, undefined, { numeric: true, sensitivity: 'base' }),
  )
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
  onSubmitFailed,
}: {
  slug: string
  currency: string
  mode: MoneyMode
  onCreated: (created: Order | null, draft: LocalOrderDraft) => Promise<void>
  onUnauthorized: () => void
  onSubmitStart: (draft: LocalOrderDraft) => void
  onSubmitFailed: (draft: LocalOrderDraft) => void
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
    const draft: LocalOrderDraft = {
      guest_name: guestName.trim(),
      note: orderNote.trim(),
      items: items.map((item) => ({
        drink_id: item.drink.id,
        quantity: item.quantity,
        note: (itemNotes[item.drink.id] ?? '').trim(),
      })),
    }
    onSubmitStart(draft)
    let settled = false
    try {
      const res = await fetch('/api/staff/orders', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(draft),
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
        settled = true
        await onCreated(created, draft)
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
      if (!settled) onSubmitFailed(draft)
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
        {sections.length === 0 && <p className="walkup-status">No menu items available</p>}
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
                      <span className="walkup-drink-kind">{itemKindLabel(itemKind(drink))}</span>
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
  const [newOrderIds, setNewOrderIds] = useState<string[]>([])
  const knownOrderIdsRef = useRef<Set<string> | null>(null)
  const pendingLocalOrdersRef = useRef<PendingLocalOrder[]>([])
  const refreshSeqRef = useRef(0)
  const lastAppliedRefreshSeqRef = useRef(0)
  const newOrderCount =
    state.kind === 'ready'
      ? newOrderIds.filter((id) =>
          state.orders.some((order) => order.id === id && order.status === 'pending'),
        ).length
      : 0
  usePageTitle(
    state.kind === 'loading'
      ? 'Checking sign-in'
      : state.kind === 'signed-out'
        ? 'Staff sign in required'
        : newOrderCount > 0
          ? `${newOrderCount} new order${newOrderCount === 1 ? '' : 's'} — Order queue`
          : 'Order queue',
  )
  const [busyIds, setBusyIds] = useState<Set<string>>(new Set())
  const [actionError, setActionError] = useState<string | null>(null)
  const [paymentDialog, setPaymentDialog] = useState<{
    orderId: string
    action: 'comp' | 'void'
    label: string
  } | null>(null)
  const [paymentReason, setPaymentReason] = useState('')
  const paymentTriggerRef = useRef<HTMLElement | null>(null)
  const paymentHeadingId = useId()
  const paymentReasonId = useId()
  const paymentReasonHintId = useId()
  const paymentDialogRef = useModalDialog(
    paymentDialog !== null,
    closePaymentDialog,
    paymentTriggerRef,
  )
  const [tables, setTables] = useState<StaffTable[]>([])
  const tablesRef = useRef<StaffTable[]>([])
  const closeBlockedTableRef = useRef<string | null>(null)
  const [tableFilter, setTableFilter] = useState('all')
  const [closingTableId, setClosingTableId] = useState<string | null>(null)
  const [formOpen, setFormOpen] = useState(false)
  const [walkUpSubmitting, setWalkUpSubmitting] = useState(false)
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

    async function fetchStaffTables(
      signal?: AbortSignal,
    ): Promise<StaffTable[] | 'unauthorized' | null> {
      try {
        const res = await fetch('/api/staff/tables', signal ? { signal } : undefined)
        if (res.status === 401) return 'unauthorized'
        if (!res.ok) return null
        const data = (await res.json()) as { tables?: unknown }
        return Array.isArray(data.tables) ? (data.tables as StaffTable[]) : null
      } catch {
        return null
      }
    }

    function applyTables(next: StaffTable[]) {
      tablesRef.current = next
      setTables(next)
    }

    function refresh(
      options: { reconcileCreated?: boolean } = {},
    ): Promise<boolean> {
      if (cancelled || pollingStoppedRef.current) return Promise.resolve(false)
      const seq = ++refreshSeqRef.current
      const trackedAtStart =
        options.reconcileCreated === false ? null : createdOrderIdRef.current
      const promise = (async () => {
        try {
          const [res, loadedTables] = await Promise.all([
            fetch('/api/staff/orders'),
            fetchStaffTables(),
          ])
          if (cancelled || pollingStoppedRef.current) return false
          if (seq < lastAppliedRefreshSeqRef.current) return true
          if (res.status === 401 || loadedTables === 'unauthorized') {
            handleUnauthorized()
            return false
          }
          if (!res.ok) return false
          const data = (await res.json()) as OrdersResponse
          if (cancelled || pollingStoppedRef.current) return false
          if (seq < lastAppliedRefreshSeqRef.current) return true
          lastAppliedRefreshSeqRef.current = seq
          if (Array.isArray(loadedTables)) applyTables(loadedTables)
          const known = knownOrderIdsRef.current
          if (known === null) {
            knownOrderIdsRef.current = new Set(data.orders.map((order) => order.id))
          } else {
            const pendingRecords = pendingLocalOrdersRef.current
            const ordersById = new Map(data.orders.map((order) => [order.id, order]))
            const fresh: Order[] = []
            for (const order of data.orders) {
              if (known.has(order.id) || order.id === createdOrderIdRef.current) continue
              const matching = pendingRecords.filter((pending) =>
                orderMatchesDraft(order, pending.draft),
              )
              if (matching.length > 0) {
                const target = matching.reduce((best, candidate) => {
                  if (candidate.matchedOrderIds.length !== best.matchedOrderIds.length) {
                    return candidate.matchedOrderIds.length < best.matchedOrderIds.length
                      ? candidate
                      : best
                  }
                  return candidate.submittedAt < best.submittedAt ? candidate : best
                })
                if (!target.matchedOrderIds.includes(order.id)) {
                  target.matchedOrderIds.push(order.id)
                }
                continue
              }
              if (order.status === 'pending') fresh.push(order)
            }
            for (const pending of [...pendingLocalOrdersRef.current]) {
              if (!pending.postSettled) continue
              const localId = selectLocalPendingOrderId(pending, ordersById)
              if (localId !== null) {
                for (const id of pending.matchedOrderIds) {
                  if (id === localId) continue
                  const order = ordersById.get(id)
                  if (order && order.status === 'pending') fresh.push(order)
                }
                pendingLocalOrdersRef.current = pendingLocalOrdersRef.current.filter(
                  (record) => record !== pending,
                )
              } else if (pending.postSettledChecksRemaining > 0) {
                pending.postSettledChecksRemaining -= 1
              } else {
                pendingLocalOrdersRef.current = pendingLocalOrdersRef.current.filter(
                  (record) => record !== pending,
                )
              }
            }
            for (const order of data.orders) known.add(order.id)
            const pendingIds = new Set(
              data.orders
                .filter((order) => order.status === 'pending')
                .map((order) => order.id),
            )
            setNewOrderIds((current) => {
              if (current.length === 0 && fresh.length === 0) return current
              const next = current.filter((id) => pendingIds.has(id))
              for (const order of fresh) {
                if (!next.includes(order.id)) next.push(order.id)
              }
              return next
            })
          }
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
          return lastAppliedRefreshSeqRef.current > seq
        }
      })()
      return promise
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
        const loadedTables = await fetchStaffTables(controller.signal)
        if (cancelled || pollingStoppedRef.current || controller.signal.aborted) return
        if (loadedTables === 'unauthorized') {
          clearLoadTimeout()
          handleUnauthorized()
          return
        }
        clearLoadTimeout()
        applyTables(Array.isArray(loadedTables) ? loadedTables : [])
        knownOrderIdsRef.current = new Set(data.orders.map((order) => order.id))
        setNewOrderIds([])
        setState({
          kind: 'ready',
          barSlug: me.bar.slug,
          barName: me.bar.name,
          currency: me.bar.currency,
          priceExponentMode: normalizeMoneyMode(me.bar.price_exponent_mode),
          paymentsEnabled: Boolean(me.bar.payments_enabled),
          role: me.role ?? 'bartender',
          orders: data.orders,
        })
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

  useEffect(() => {
    const blockedId = closeBlockedTableRef.current
    if (!blockedId) return
    const blocked = tables.find((table) => table.id === blockedId)
    if (blocked && (blocked.active_order_count ?? 0) > 0) return
    closeBlockedTableRef.current = null
    setActionError((current) => (current === ACTIVE_ORDERS_DETAIL ? null : current))
  }, [tables])

  function clearCreated() {
    setCreatedMessage(null)
    setCreatedOrderId(null)
    createdOrderIdRef.current = null
    revealedOrderRef.current = null
  }

  function releaseNewOrderAlerts(ids: string[]) {
    if (ids.length === 0) return
    setNewOrderIds((current) => {
      let changed = false
      const next = [...current]
      for (const id of ids) {
        if (!next.includes(id)) {
          next.push(id)
          changed = true
        }
      }
      return changed ? next : current
    })
  }

  function handleWalkUpSubmitStart(draft: LocalOrderDraft) {
    clearCreated()
    setWalkUpSubmitting(true)
    pendingLocalOrdersRef.current.push({
      draft,
      submittedAt: Date.now(),
      matchedOrderIds: [],
      postSettled: false,
      postSettledChecksRemaining: 0,
    })
  }

  function handleWalkUpSubmitFailed(draft: LocalOrderDraft) {
    setWalkUpSubmitting(false)
    const pending = pendingLocalOrdersRef.current.find(
      (record) => record.draft === draft,
    )
    if (!pending) return
    pendingLocalOrdersRef.current = pendingLocalOrdersRef.current.filter(
      (record) => record !== pending,
    )
    releaseNewOrderAlerts(pending.matchedOrderIds)
  }

  async function handleOrderCreated(created: Order | null, draft: LocalOrderDraft) {
    setFormOpen(false)
    const pending = pendingLocalOrdersRef.current.find(
      (record) => record.draft === draft,
    )
    if (pending) {
      pendingLocalOrdersRef.current = pendingLocalOrdersRef.current.filter(
        (record) => record !== pending,
      )
    }
    if (created) {
      const guestName = created.guest_name?.trim() || 'Guest'
      setCreatedMessage(`Order added for ${guestName}`)
      setCreatedOrderId(created.id)
      createdOrderIdRef.current = created.id
      knownOrderIdsRef.current?.add(created.id)
      const concurrentIds = (pending?.matchedOrderIds ?? []).filter(
        (id) => id !== created.id,
      )
      setNewOrderIds((current) => {
        const next = current.filter((id) => id !== created.id)
        for (const id of concurrentIds) {
          if (!next.includes(id)) next.push(id)
        }
        return next
      })
    } else {
      setCreatedMessage('Order added')
      setCreatedOrderId(null)
      createdOrderIdRef.current = null
      if (pending) {
        pending.postSettled = true
        pending.postSettledChecksRemaining = 2
        pendingLocalOrdersRef.current.push(pending)
      } else {
        pendingLocalOrdersRef.current.push({
          draft,
          submittedAt: Date.now(),
          matchedOrderIds: [],
          postSettled: true,
          postSettledChecksRemaining: 2,
        })
      }
    }
    try {
      await refreshRef.current({ reconcileCreated: false })
    } finally {
      setWalkUpSubmitting(false)
    }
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

  async function applyUpdatedOrder(updated: Order) {
    if (!aliveRef.current) return
    if (updated.id === createdOrderId || TERMINAL_STATUSES.has(updated.status)) {
      clearCreated()
    }
    setNewOrderIds((current) =>
      current.includes(updated.id)
        ? current.filter((id) => id !== updated.id)
        : current,
    )
    setState((current) => {
      if (current.kind !== 'ready') return current
      const orders = TERMINAL_STATUSES.has(updated.status)
        ? current.orders.filter((order) => order.id !== updated.id)
        : current.orders.map((order) => (order.id === updated.id ? updated : order))
      return { ...current, orders }
    })
    await refreshRef.current()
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
        const detail = await readErrorDetail(res)
        if (!aliveRef.current) return
        setActionError(detail || 'Order changed — refreshing')
        await refreshRef.current()
        return
      }
      if (!res.ok) {
        setActionError('Could not update order')
        return
      }
      const updated = (await res.json()) as Order
      await applyUpdatedOrder(updated)
    } catch {
      if (aliveRef.current) {
        setActionError('Could not update order')
      }
    } finally {
      setBusy(orderId, false)
    }
  }

  function openPaymentDialog(
    orderId: string,
    action: 'comp' | 'void',
    label: string,
    trigger: HTMLButtonElement,
  ) {
    paymentTriggerRef.current = trigger
    setPaymentReason('')
    setPaymentDialog({ orderId, action, label })
  }

  function closePaymentDialog() {
    setPaymentDialog(null)
    setPaymentReason('')
  }

  function confirmPaymentDialog() {
    if (!paymentDialog) return
    const { orderId, action } = paymentDialog
    const reason = paymentReason.trim()
    closePaymentDialog()
    void updatePayment(orderId, action, reason)
  }

  async function updatePayment(orderId: string, action: 'comp' | 'void', reason: string) {
    if (busyRef.current.has(orderId)) return
    setActionError(null)
    setBusy(orderId, true)
    try {
      const res = await fetch(
        `/api/staff/orders/${encodeURIComponent(orderId)}/payment`,
        {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ action, reason }),
        },
      )
      if (!aliveRef.current) return
      if (res.status === 401) {
        handleUnauthorized()
        return
      }
      if (res.status === 409) {
        const detail = await readErrorDetail(res)
        if (!aliveRef.current) return
        setActionError(detail || 'Order changed — refreshing')
        await refreshRef.current()
        return
      }
      if (!res.ok) {
        setActionError('Could not update payment')
        return
      }
      const updated = (await res.json()) as Order
      await applyUpdatedOrder(updated)
    } catch {
      if (aliveRef.current) {
        setActionError('Could not update payment')
      }
    } finally {
      setBusy(orderId, false)
    }
  }

  async function closeTableSession(table: StaffTable) {
    if (closingTableId !== null) return
    if (
      !window.confirm(
        `Close table ${table.label} session? Guests will start a new visit.`,
      )
    ) {
      return
    }
    setActionError(null)
    setClosingTableId(table.id)
    try {
      const res = await fetch(`/api/staff/tables/${encodeURIComponent(table.id)}/close`, {
        method: 'POST',
      })
      if (!aliveRef.current) return
      if (res.status === 401) {
        handleUnauthorized()
        return
      }
      if (!res.ok) {
        let detail = ''
        try {
          const body = (await res.json()) as { detail?: unknown }
          if (typeof body.detail === 'string') detail = body.detail
        } catch {
          // Non-JSON error body falls back to the generic message.
        }
        if (!aliveRef.current) return
        setActionError(detail || 'Could not close table session')
        if (res.status === 409) {
          if (detail === ACTIVE_ORDERS_DETAIL) {
            closeBlockedTableRef.current = table.id
          }
          const refreshed = await refreshRef.current()
          if (aliveRef.current && refreshed && detail === SESSION_CHANGED_DETAIL) {
            setActionError(null)
          }
        }
        return
      }
      const body = (await res.json()) as { table?: StaffTable }
      if (!aliveRef.current) return
      if (body.table) {
        const updated = body.table
        const next = tablesRef.current.map((item) =>
          item.id === updated.id ? { ...item, ...updated } : item,
        )
        tablesRef.current = next
        setTables(next)
      }
      setCreatedMessage(`Table ${table.label} session closed — next visit starts fresh`)
      await refreshRef.current()
    } catch {
      if (aliveRef.current) setActionError('Could not close table session')
    } finally {
      if (aliveRef.current) setClosingTableId(null)
    }
  }

  async function createCheckoutLink(orderId: string) {
    if (busyRef.current.has(orderId)) return
    setActionError(null)
    setBusy(orderId, true)
    try {
      const res = await fetch(
        `/api/staff/orders/${encodeURIComponent(orderId)}/checkout-session`,
        { method: 'POST' },
      )
      if (!aliveRef.current) return
      if (res.status === 401) {
        handleUnauthorized()
        return
      }
      if (res.status === 202) {
        let detail = ''
        try {
          const body = (await res.json()) as { detail?: unknown }
          if (typeof body.detail === 'string') detail = body.detail
        } catch {
          // Non-JSON body falls back to the generic creating message.
        }
        setActionError(detail || 'Checkout link is being created — try again shortly.')
        return
      }
      if (!res.ok) {
        let detail = ''
        try {
          const body = (await res.json()) as { detail?: unknown }
          if (typeof body.detail === 'string') detail = body.detail
        } catch {
          // Non-JSON error body falls back to the generic message.
        }
        setActionError(detail || 'Could not create checkout link')
        if (res.status === 409) {
          await refreshRef.current()
        }
        return
      }
      const session = (await res.json()) as {
        checkout_url?: string | null
        expires_at?: string | null
      }
      const checkoutUrl = session.checkout_url
      if (!aliveRef.current) return
      if (checkoutUrl) {
        setState((current) => {
          if (current.kind !== 'ready') return current
          return {
            ...current,
            orders: current.orders.map((order) =>
              order.id === orderId
                ? {
                    ...order,
                    checkout_url: checkoutUrl,
                    expires_at: session.expires_at ?? null,
                    payment_state: 'open',
                  }
                : order,
            ),
          }
        })
      }
    } catch {
      if (aliveRef.current) setActionError('Could not create checkout link')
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
        <StaffSignInRequired />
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

  const orderNames = orderAccessibleNames(state.orders)
  const tableOptions = mergeTableOptions(tables, state.orders)
  // Staleness is evaluated at render time from the tablet clock.
  // oxlint-disable-next-line react/purity
  const now = Date.now()
  const filteredOrders = state.orders.filter((order) => {
    if (tableFilter === 'all') return true
    if (tableFilter === 'unassigned') return !order.table_id
    return order.table_id === tableFilter
  })
  const visibleOrders = [
    ...filteredOrders.filter((order) => staleOrderAgeMs(order, now) === null),
    ...filteredOrders.filter((order) => staleOrderAgeMs(order, now) !== null),
  ]
  const newOrderAlertOrders = state.orders.filter(
    (order) => order.status === 'pending' && newOrderIds.includes(order.id),
  )
  const newOrderAlertMessage =
    newOrderAlertOrders.length > 0
      ? `${
          newOrderAlertOrders.length === 1
            ? 'New order received'
            : `${newOrderAlertOrders.length} new orders received`
        }: ${newOrderAlertOrders.map(baseDisplayName).join(', ')}`
      : null
  const paymentDialogHeading = paymentDialog
    ? `${paymentDialog.action === 'comp' ? 'Comp' : 'Void'} order for ${paymentDialog.label}?`
    : ''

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
            disabled={walkUpSubmitting}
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
      <div className="queue-toolbar">
        <label htmlFor="queue-table-filter">Filter by table</label>
        <select
          id="queue-table-filter"
          value={tableFilter}
          onChange={(event) => setTableFilter(event.target.value)}
        >
          <option value="all">All tables</option>
          <option value="unassigned">Walk-up / unassigned</option>
          {tableOptions.map((table) => (
            <option key={table.id} value={table.id}>
              Table {table.label}
            </option>
          ))}
        </select>
      </div>
      {tables.length > 0 && (
        <section className="table-sessions" aria-labelledby="table-sessions-heading">
          <h2 id="table-sessions-heading">Table sessions</h2>
          <ul className="table-sessions-list">
            {tables.map((table) => {
              const activeCount = table.active_order_count ?? 0
              const closing = closingTableId === table.id
              return (
                <li key={table.id} className="table-session">
                  <div className="table-session-info">
                    <div className="table-session-heading">
                      <span className="table-session-label">Table {table.label}</span>
                      <span
                        className={`table-session-status ${
                          table.is_active ? 'is-active' : 'is-inactive'
                        }`}
                      >
                        {table.is_active ? 'Active' : 'Inactive'}
                      </span>
                    </div>
                    <span className="table-session-meta">
                      {activeCount > 0
                        ? `${activeCount} active order${activeCount === 1 ? '' : 's'}`
                        : 'No active orders'}
                      {table.session_closed_at
                        ? ` · Last closed ${formatTime(table.session_closed_at)}`
                        : ''}
                    </span>
                  </div>
                  <button
                    type="button"
                    className="table-session-close"
                    disabled={closing || !table.is_active}
                    onClick={() => void closeTableSession(table)}
                  >
                    {closing ? 'Closing…' : `Close table ${table.label} session`}
                  </button>
                </li>
              )
            })}
          </ul>
        </section>
      )}
      {formOpen && (
        <WalkUpOrderForm
          slug={state.barSlug}
          currency={state.currency}
          mode={state.priceExponentMode}
          onCreated={handleOrderCreated}
          onUnauthorized={handleUnauthorized}
          onSubmitStart={handleWalkUpSubmitStart}
          onSubmitFailed={handleWalkUpSubmitFailed}
        />
      )}
      <div
        className={
          createdMessage || newOrderAlertMessage
            ? 'queue-status-row'
            : 'queue-status-row queue-status-row-empty'
        }
      >
        <div
          className={
            createdMessage || newOrderAlertMessage
              ? 'queue-status-message'
              : 'visually-hidden'
          }
          role="status"
          aria-live="polite"
          aria-atomic="true"
        >
          {createdMessage && <span className="queue-created-message">{createdMessage}</span>}
          {createdMessage && newOrderAlertMessage ? ' ' : ''}
          {newOrderAlertMessage && (
            <span className="queue-new-order-alert">{newOrderAlertMessage}</span>
          )}
        </div>
        {newOrderAlertMessage && (
          <button
            type="button"
            className="queue-new-order-dismiss"
            aria-label="Dismiss new order alert"
            onClick={() => setNewOrderIds([])}
          >
            Dismiss
          </button>
        )}
      </div>
      {actionError && (
        <p className="queue-alert" role="alert">
          {actionError}
        </p>
      )}
      {state.orders.length === 0 ? (
        <p className="queue-empty">No active orders</p>
      ) : visibleOrders.length === 0 ? (
        <p className="queue-empty">No active orders for this filter</p>
      ) : (
        <ul className="queue-list">
          {visibleOrders.map((order) => {
            const paymentActionEligible =
              state.paymentsEnabled &&
              order.payment_status === 'unpaid' &&
              !TERMINAL_STATUSES.has(order.status)
            const paidPositiveTotal =
              order.payment_status === 'paid' && order.total_cents > 0
            const actions = (ACTIONS[order.status] ?? []).filter(
              (action) =>
                !(
                  (paymentActionEligible &&
                    (action.target === 'accepted' || action.target === 'cancelled')) ||
                  (paidPositiveTotal && action.target === 'cancelled')
                ),
            )
            const canVoid =
              paymentActionEligible && VOIDABLE_UNPAID_STATUSES.has(order.status)
            const busy = busyIds.has(order.id)
            const isNew = order.id === createdOrderId
            const staleAgeMs = staleOrderAgeMs(order, now)
            const stale = staleAgeMs !== null
            const orderCurrency = order.currency || state.currency
            const orderMode = normalizeMoneyMode(order.price_exponent_mode)
            const names = orderNames.get(order.id) ?? {
              heading: baseDisplayName(order),
              headingDetail: '',
              labelSuffix: baseDisplayName(order),
            }
            const cardClassName = [
              'queue-card',
              isNew ? 'queue-card-new' : '',
              stale ? 'queue-card-stale' : '',
            ]
              .filter(Boolean)
              .join(' ')
            return (
              <li
                key={order.id}
                ref={(element) => {
                  if (element) cardRefs.current.set(order.id, element)
                  else cardRefs.current.delete(order.id)
                }}
                className={cardClassName}
                data-new={isNew ? 'true' : undefined}
                data-stale={stale ? 'true' : undefined}
              >
                <div className="queue-card-header">
                  <div>
                    {order.table_label && (
                      <p className="queue-table">Table {order.table_label}</p>
                    )}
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
                    {staleAgeMs !== null && (
                      <span className="queue-stale-badge">
                        Stale · {formatStaleAge(staleAgeMs)}
                      </span>
                    )}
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
                <p className="queue-payment">{paymentStatusLabel(order.payment_status)}</p>
                {order.payment_state && (
                  <p className="queue-payment-state">
                    {paymentStateLabel(order.payment_state)}
                  </p>
                )}
                {order.checkout_url ? (
                  <PayLink url={order.checkout_url} expiresAt={order.expires_at} />
                ) : order.payment_status === 'unpaid' &&
                  state.paymentsEnabled &&
                  order.payment_state !== 'processing' ? (
                  <button
                    type="button"
                    className="queue-checkout-button"
                    disabled={busy}
                    onClick={() => void createCheckoutLink(order.id)}
                  >
                    Create checkout link
                  </button>
                ) : null}
                {(actions.length > 0 || paymentActionEligible) && (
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
                    {paymentActionEligible && (
                      <button
                        type="button"
                        aria-label={`Comp order for ${names.labelSuffix}`}
                        disabled={busy}
                        onClick={(event) =>
                          openPaymentDialog(
                            order.id,
                            'comp',
                            names.labelSuffix,
                            event.currentTarget,
                          )
                        }
                      >
                        Comp
                      </button>
                    )}
                    {canVoid && (
                      <button
                        type="button"
                        aria-label={`Void order for ${names.labelSuffix}`}
                        className="queue-cancel"
                        disabled={busy}
                        onClick={(event) =>
                          openPaymentDialog(
                            order.id,
                            'void',
                            names.labelSuffix,
                            event.currentTarget,
                          )
                        }
                      >
                        Void
                      </button>
                    )}
                  </div>
                )}
              </li>
            )
          })}
        </ul>
      )}
      {paymentDialog && (
        <div className="queue-payment-overlay">
          <div
            ref={paymentDialogRef}
            className="queue-payment-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby={paymentHeadingId}
            tabIndex={-1}
          >
            <div className="queue-payment-dialog-header">
              <h2 id={paymentHeadingId}>{paymentDialogHeading}</h2>
              <button
                type="button"
                className="queue-payment-close"
                onClick={closePaymentDialog}
              >
                Close
              </button>
            </div>
            <div className="queue-payment-field">
              <label htmlFor={paymentReasonId}>Reason (optional)</label>
              <textarea
                id={paymentReasonId}
                rows={3}
                maxLength={200}
                value={paymentReason}
                aria-describedby={paymentReasonHintId}
                onChange={(event) => setPaymentReason(event.target.value)}
              />
              <p id={paymentReasonHintId} className="queue-payment-hint">
                Optional — up to 200 characters.
              </p>
            </div>
            <button
              type="button"
              className="queue-payment-confirm"
              onClick={confirmPaymentDialog}
            >
              Confirm {paymentDialog.action}
            </button>
          </div>
        </div>
      )}
    </main>
  )
}
