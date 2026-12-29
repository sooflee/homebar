import { useEffect, useRef, useState } from 'react'
import { Link, useParams } from 'react-router-dom'

import FeedbackForm from '../FeedbackForm'
import { trackFunnelEvent } from '../funnelAnalytics'
import { getGuestToken } from '../guestToken'
import {
  formatMoney,
  normalizeMoneyMode,
  paymentStateLabel,
  paymentStatusLabel,
} from '../money'
import type { MoneyMode } from '../money'
import { statusLabel } from '../orderStatus'
import { usePageTitle } from '../usePageTitle'
import './GuestOrdersPage.css'

type Bar = {
  slug?: string
  name: string
  currency: string
  payments_enabled: boolean
}

type OrderItem = {
  id: string
  drink_id: string | null
  drink_name: string
  unit_price_cents: number
  quantity: number
  note: string
}

type OrderEvent = {
  id: string
  status: string
  actor_role: string
  created_at: string
}

type Order = {
  id: string
  guest_name: string
  status: string
  payment_status: string
  payment_state?: string | null
  checkout_url?: string | null
  expires_at?: string | null
  total_cents: number
  currency?: string | null
  price_exponent_mode?: MoneyMode | null
  table_id?: string | null
  table_label?: string | null
  note: string
  created_at: string
  updated_at: string
  items: OrderItem[]
  status_history: OrderEvent[]
}

type OrdersResponse = {
  orders: Order[]
}

type OrdersState =
  | { status: 'loading' }
  | { status: 'not-found' }
  | { status: 'error' }
  | {
      status: 'ready'
      barSlug: string
      barName: string
      currency: string
      paymentsEnabled: boolean
      tableLabel: string | null
      orders: Order[]
    }

const POLL_INTERVAL_MS = 3000
const ACTIVE_STATUSES = new Set(['pending', 'accepted', 'preparing', 'ready'])
const UNPAYABLE_STATUSES = new Set(['served', 'cancelled'])
const STAFF_ROLES = new Set(['staff', 'server', 'bartender', 'admin'])
const MAX_AUTO_RETRIES = 2
const DEFAULT_RETRY_DELAY_SECONDS = 5
const MAX_RETRY_DELAY_SECONDS = 60

function actorLabel(role: string, status: string): string {
  if (role === 'guest') {
    return status === 'pending' ? 'Placed by you' : 'Updated by you'
  }
  if (STAFF_ROLES.has(role)) {
    return status === 'pending' ? 'Placed by staff' : 'Updated by staff'
  }
  return 'Updated'
}

function guestName(order: Order): string {
  return (order.guest_name ?? '').trim() || 'Guest'
}

function formatTime(timestamp: string): string {
  const date = new Date(timestamp)
  return Number.isNaN(date.getTime()) ? timestamp : date.toLocaleString()
}

function hasActiveOrders(orders: Order[]): boolean {
  return orders.some((order) => ACTIVE_STATUSES.has(order.status))
}

function describeOrder(order: Order): string {
  const name = order.guest_name.trim()
  const prefix = name ? `Order for ${name}` : 'Order'
  if (order.items.length === 0) {
    return prefix
  }
  const items = order.items
    .map((item) => `${item.drink_name} × ${item.quantity}`)
    .join(', ')
  return `${prefix} (${items})`
}

function isHttpUrl(value: unknown): value is string {
  if (typeof value !== 'string') return false
  try {
    const parsed = new URL(value)
    return parsed.protocol === 'http:' || parsed.protocol === 'https:'
  } catch {
    return false
  }
}

function responseDetail(body: unknown): string | null {
  if (
    body &&
    typeof body === 'object' &&
    'detail' in body &&
    typeof body.detail === 'string'
  ) {
    return body.detail
  }
  return null
}

function defaultRedirect(url: string) {
  window.location.assign(url)
}

function retryDelayMs(response: Response): number {
  const header = response.headers?.get('Retry-After') ?? null
  const parsed = header === null ? Number.NaN : Number.parseInt(header, 10)
  const seconds = Number.isFinite(parsed)
    ? Math.min(MAX_RETRY_DELAY_SECONDS, Math.max(0, parsed))
    : DEFAULT_RETRY_DELAY_SECONDS
  return seconds * 1000
}

function OrderCard({
  order,
  currency,
  slug,
  tableToken,
  paymentsEnabled,
  redirect,
  onRefresh,
}: {
  order: Order
  currency: string
  slug: string
  tableToken?: string
  paymentsEnabled: boolean
  redirect: (url: string) => void
  onRefresh: () => void
}) {
  const orderCurrency = order.currency || currency
  const orderMode = normalizeMoneyMode(order.price_exponent_mode)
  const menuBase = tableToken
    ? `/t/${encodeURIComponent(tableToken)}`
    : `/b/${encodeURIComponent(slug)}`
  const [paying, setPaying] = useState(false)
  const [checkoutPending, setCheckoutPending] = useState(false)
  const [payMessage, setPayMessage] = useState<{
    kind: 'status' | 'error'
    message: string
  } | null>(null)
  const inFlightRef = useRef(false)
  const retryTimer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined)
  const canPay =
    paymentsEnabled &&
    order.payment_status === 'unpaid' &&
    !UNPAYABLE_STATUSES.has(order.status) &&
    order.payment_state !== 'processing'
  const orderPayable =
    order.payment_status === 'unpaid' && !UNPAYABLE_STATUSES.has(order.status)
  const visiblePayMessage =
    payMessage &&
    orderPayable &&
    (payMessage.kind === 'error' ||
      !order.payment_state ||
      order.payment_state === 'creating')
      ? payMessage
      : null

  useEffect(() => {
    return () => {
      if (retryTimer.current !== undefined) {
        clearTimeout(retryTimer.current)
        retryTimer.current = undefined
      }
    }
  }, [])

  useEffect(() => {
    if (!canPay) {
      if (retryTimer.current !== undefined) {
        clearTimeout(retryTimer.current)
        retryTimer.current = undefined
      }
      return
    }
    if (!checkoutPending || order.payment_state !== 'open') return
    const target = order.checkout_url
    if (!isHttpUrl(target)) return
    if (order.expires_at) {
      const expiresAt = Date.parse(order.expires_at)
      if (Number.isFinite(expiresAt) && expiresAt <= Date.now()) return
    }
    if (retryTimer.current !== undefined) {
      clearTimeout(retryTimer.current)
      retryTimer.current = undefined
    }
    redirect(target)
  }, [
    canPay,
    checkoutPending,
    order.checkout_url,
    order.expires_at,
    order.payment_state,
    redirect,
  ])

  async function startPayment(
    options: { auto?: boolean; retriesLeft?: number } = {},
  ) {
    if (inFlightRef.current) return
    if (retryTimer.current !== undefined) {
      clearTimeout(retryTimer.current)
      retryTimer.current = undefined
    }
    inFlightRef.current = true
    setPaying(true)
    if (!options.auto) {
      setPayMessage(null)
      setCheckoutPending(false)
    }
    const retriesLeft = options.retriesLeft ?? MAX_AUTO_RETRIES
    const checkoutUrl = tableToken
      ? `/api/bars/_tables/${encodeURIComponent(tableToken)}/orders/${encodeURIComponent(order.id)}/checkout-session`
      : `/api/bars/${encodeURIComponent(slug)}/orders/${encodeURIComponent(order.id)}/checkout-session`
    try {
      const res = await fetch(checkoutUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ guest_token: getGuestToken() }),
      })
      let body: unknown = null
      try {
        body = await res.json()
      } catch {
        body = null
      }
      if (res.status === 202) {
        setPayMessage({
          kind: 'status',
          message:
            responseDetail(body) ||
            'Checkout session is being created — try again shortly.',
        })
        setCheckoutPending(true)
        onRefresh()
        if (retriesLeft > 0) {
          retryTimer.current = setTimeout(() => {
            retryTimer.current = undefined
            void startPayment({ auto: true, retriesLeft: retriesLeft - 1 })
          }, retryDelayMs(res))
        }
        return
      }
      setCheckoutPending(false)
      if (res.status === 404) {
        onRefresh()
        return
      }
      if (!res.ok) {
        setPayMessage({
          kind: 'error',
          message: responseDetail(body) || 'Could not start payment. Please try again.',
        })
        return
      }
      const target =
        body && typeof body === 'object' && 'checkout_url' in body
          ? body.checkout_url
          : null
      if (!isHttpUrl(target)) {
        setPayMessage({
          kind: 'error',
          message: 'Invalid checkout link',
        })
        return
      }
      redirect(target)
    } catch {
      setCheckoutPending(false)
      setPayMessage({
        kind: 'error',
        message: 'Could not start payment. Please try again.',
      })
    } finally {
      inFlightRef.current = false
      setPaying(false)
    }
  }

  return (
    <li className="order-card">
      <div className="order-card-header">
        <span className="order-guest-name">{guestName(order)}</span>
        <span className="order-status-badge" data-status={order.status}>
          {statusLabel(order.status)}
        </span>
      </div>
      {order.table_label && <p className="order-table">Table {order.table_label}</p>}
      <ul className="order-items">
        {order.items.map((item) => (
          <li key={item.id} className="order-item">
            <div className="order-item-line">
              <span>
                {item.drink_name} × {item.quantity}
              </span>
              <span className="order-item-price">
                {formatMoney(item.unit_price_cents * item.quantity, orderCurrency, {
                  mode: orderMode,
                })}
              </span>
            </div>
            {item.note && <p className="order-item-note">Note: {item.note}</p>}
          </li>
        ))}
      </ul>
      {order.note && <p className="order-note">Note: {order.note}</p>}
      <p className="order-total">
        Total {formatMoney(order.total_cents, orderCurrency, { mode: orderMode })}
      </p>
      {paymentsEnabled && (
        <>
          <p className="order-payment">{paymentStatusLabel(order.payment_status)}</p>
          {order.payment_state && (
            <p className="order-payment-state">
              {paymentStateLabel(order.payment_state)}
            </p>
          )}
        </>
      )}
      {visiblePayMessage && (
        <p
          className={
            visiblePayMessage.kind === 'error'
              ? 'order-pay-error'
              : 'order-pay-status'
          }
          role={visiblePayMessage.kind === 'error' ? 'alert' : 'status'}
        >
          {visiblePayMessage.message}
        </p>
      )}
      <div className="order-card-actions">
        {canPay && (
          <button
            type="button"
            className="order-pay-button"
            aria-label={`Pay now: ${describeOrder(order)} placed ${formatTime(order.created_at)}`}
            disabled={paying}
            aria-busy={paying || undefined}
            onClick={() => void startPayment()}
          >
            Pay now
          </button>
        )}
        <Link
          to={`${menuBase}?reorder=${encodeURIComponent(order.id)}`}
          className="order-again-link"
          aria-label={`Order again: ${describeOrder(order)} placed ${formatTime(order.created_at)}`}
        >
          Order again
        </Link>
      </div>
      {order.status_history.length > 0 && (
        <ol className="order-history">
          {order.status_history.map((event) => (
            <li key={event.id} className="order-history-entry">
              <span className="order-history-status">{statusLabel(event.status)}</span>
              <span className="order-history-actor">
                {actorLabel(event.actor_role, event.status)}
              </span>
              <time dateTime={event.created_at}>{formatTime(event.created_at)}</time>
            </li>
          ))}
        </ol>
      )}
    </li>
  )
}

export const path = '/b/:slug/orders'

export default function GuestOrdersPage({
  redirect = defaultRedirect,
}: {
  redirect?: (url: string) => void
} = {}) {
  const { slug = '', qrToken } = useParams()
  const tableToken = qrToken || undefined
  const tableMode = Boolean(tableToken)
  const [state, setState] = useState<OrdersState>({ status: 'loading' })
  const [loadAttempt, setLoadAttempt] = useState(0)
  usePageTitle(
    state.status === 'loading'
      ? 'Loading orders'
      : state.status === 'not-found'
        ? tableMode
          ? 'Table unavailable'
          : 'Restaurant not found'
        : state.status === 'error'
          ? 'Could not load orders'
          : 'Your orders',
  )
  const [announcement, setAnnouncement] = useState('')
  const trackedOrdersSlug = useRef<string | null>(null)

  useEffect(() => {
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    let lastOrders: Order[] = []

    const token = getGuestToken()
    const encodedSlug = encodeURIComponent(slug)
    const encodedTable = encodeURIComponent(tableToken ?? '')
    const barUrl = tableMode
      ? `/api/bars/_tables/${encodedTable}`
      : `/api/bars/${encodedSlug}`
    const ordersUrl = tableMode
      ? `/api/bars/_tables/${encodedTable}/orders?guest_token=${encodeURIComponent(token)}`
      : `/api/bars/${encodedSlug}/orders?guest_token=${encodeURIComponent(token)}`

    function clearTimer() {
      if (timer !== undefined) {
        clearTimeout(timer)
        timer = undefined
      }
    }

    function schedulePoll() {
      clearTimer()
      if (cancelled) return
      timer = setTimeout(() => {
        void poll()
      }, POLL_INTERVAL_MS)
    }

    async function poll() {
      try {
        const res = await fetch(ordersUrl)
        if (cancelled) return
        if (!res.ok) {
          if (hasActiveOrders(lastOrders)) schedulePoll()
          return
        }
        const data = (await res.json()) as OrdersResponse
        if (cancelled) return
        const previousStatusById = new Map(
          lastOrders.map((order) => [order.id, order.status]),
        )
        const changes = data.orders
          .filter(
            (order) =>
              previousStatusById.has(order.id) &&
              previousStatusById.get(order.id) !== order.status,
          )
          .map((order) => `${describeOrder(order)}: ${statusLabel(order.status)}`)
        if (changes.length > 0) {
          setAnnouncement(changes.join('; '))
        }
        lastOrders = data.orders
        setState((current) =>
          current.status === 'ready' ? { ...current, orders: lastOrders } : current,
        )
        if (hasActiveOrders(lastOrders)) schedulePoll()
      } catch {
        if (!cancelled && hasActiveOrders(lastOrders)) schedulePoll()
      }
    }

    async function load() {
      try {
        const [barRes, ordersRes] = await Promise.all([fetch(barUrl), fetch(ordersUrl)])
        if (cancelled) return
        if (
          barRes.status === 404 ||
          (tableMode && barRes.status === 410) ||
          ordersRes.status === 404 ||
          (tableMode && ordersRes.status === 410)
        ) {
          setState({ status: 'not-found' })
          return
        }
        if (!barRes.ok || !ordersRes.ok) {
          setState({ status: 'error' })
          return
        }
        const menu = (await barRes.json()) as {
          bar: Bar
          table?: { id: string; label: string } | null
        }
        const data = (await ordersRes.json()) as OrdersResponse
        if (cancelled) return
        lastOrders = data.orders
        const barSlug = menu.bar?.slug || slug
        if (trackedOrdersSlug.current !== barSlug) {
          trackedOrdersSlug.current = barSlug
          trackFunnelEvent('orders_viewed', barSlug)
        }
        setAnnouncement('')
        setState({
          status: 'ready',
          barSlug,
          barName: menu.bar.name,
          currency: menu.bar.currency,
          paymentsEnabled: Boolean(menu.bar.payments_enabled),
          tableLabel: menu.table?.label ?? null,
          orders: data.orders,
        })
        if (hasActiveOrders(lastOrders)) schedulePoll()
      } catch {
        if (!cancelled) {
          setState({ status: 'error' })
        }
      }
    }

    void load()
    return () => {
      cancelled = true
      clearTimer()
    }
  }, [slug, tableToken, tableMode, loadAttempt])

  if (state.status === 'loading') {
    return (
      <main className="orders-page">
        <p className="orders-status">Loading orders…</p>
      </main>
    )
  }
  if (state.status === 'not-found') {
    return (
      <main className="orders-error">
        <h1>{tableMode ? 'Table unavailable' : 'Restaurant not found'}</h1>
        <p>
          {tableMode ? (
            <>
              This table link is invalid or no longer active. Scan the QR code on your
              table again, or use <Link to="/">Back to Opentap</Link>.
            </>
          ) : (
            <>
              We couldn&apos;t find a restaurant at this link. Check the link for typos, or use{' '}
              <Link to="/">Back to Opentap</Link>.
            </>
          )}
        </p>
      </main>
    )
  }
  if (state.status === 'error') {
    return (
      <main className="orders-error">
        <h1>Could not load orders</h1>
        <p>
          Something went wrong while loading your orders. Please try again later, or{' '}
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

  return (
    <main className="orders-page">
      <p
        className="orders-live-region"
        role="status"
        aria-live="polite"
        aria-atomic="true"
        aria-label="Order status updates"
      >
        {announcement}
      </p>
      <header className="orders-header">
        <div>
          <h1>Your orders</h1>
          {state.barName && <p className="orders-bar-name">{state.barName}</p>}
          {state.tableLabel && (
            <p className="orders-table">Table {state.tableLabel}</p>
          )}
        </div>
        <div className="feedback-header-group">
          <Link
            to={
              tableMode
                ? `/t/${encodeURIComponent(tableToken ?? '')}`
                : `/b/${encodeURIComponent(state.barSlug)}`
            }
            className="orders-back-link"
          >
            Back to menu
          </Link>
          <FeedbackForm
            endpoint={`/api/bars/${encodeURIComponent(state.barSlug)}/feedback`}
          />
        </div>
      </header>
      {hasActiveOrders(state.orders) && (
        <p className="orders-auto-refresh">
          Status updates automatically while this page is open
        </p>
      )}
      {state.orders.length === 0 ? (
        <p className="orders-empty">No orders yet</p>
      ) : (
        <ul className="orders-list">
          {state.orders.map((order) => (
            <OrderCard
              key={order.id}
              order={order}
              currency={state.currency}
              slug={state.barSlug}
              tableToken={tableToken}
              paymentsEnabled={state.paymentsEnabled}
              redirect={redirect}
              onRefresh={() => setLoadAttempt((n) => n + 1)}
            />
          ))}
        </ul>
      )}
    </main>
  )
}
