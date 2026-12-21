import { useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import './StaffQueuePage.css'

type Bar = {
  name: string
  currency: string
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
  note: string
  created_at: string
  updated_at: string
  items: OrderItem[]
}

type OrdersResponse = {
  orders: Order[]
}

type QueueState =
  | { kind: 'loading' }
  | { kind: 'signed-out' }
  | { kind: 'error' }
  | { kind: 'ready'; barName: string; currency: string; orders: Order[] }

type Action = { label: string; target: string }

const POLL_MS = 3000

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

function formatTime(timestamp: string): string {
  const date = new Date(timestamp)
  return Number.isNaN(date.getTime()) ? timestamp : date.toLocaleString()
}

export const path = '/staff/queue'

export default function StaffQueuePage() {
  const [state, setState] = useState<QueueState>({ kind: 'loading' })
  const [busyIds, setBusyIds] = useState<Set<string>>(new Set())
  const [actionError, setActionError] = useState<string | null>(null)
  const refreshRef = useRef<() => Promise<boolean>>(async () => false)
  const busyRef = useRef<Set<string>>(new Set())
  const aliveRef = useRef(true)

  useEffect(() => {
    let cancelled = false
    let interval: ReturnType<typeof setInterval> | undefined
    aliveRef.current = true

    async function refresh(): Promise<boolean> {
      try {
        const res = await fetch('/api/staff/orders')
        if (cancelled) return false
        if (res.status === 401) {
          setState({ kind: 'signed-out' })
          return false
        }
        if (!res.ok) return false
        const data = (await res.json()) as OrdersResponse
        if (cancelled) return false
        setState((current) =>
          current.kind === 'ready' ? { ...current, orders: data.orders } : current,
        )
        return true
      } catch {
        // Keep the current queue on transient polling failures.
        return false
      }
    }
    refreshRef.current = refresh

    async function load() {
      try {
        const [meRes, ordersRes] = await Promise.all([
          fetch('/api/staff/me'),
          fetch('/api/staff/orders'),
        ])
        if (cancelled) return
        if (meRes.status === 401 || ordersRes.status === 401) {
          setState({ kind: 'signed-out' })
          return
        }
        if (!meRes.ok || !ordersRes.ok) {
          setState({ kind: 'error' })
          return
        }
        const me = (await meRes.json()) as { bar: Bar }
        const data = (await ordersRes.json()) as OrdersResponse
        if (cancelled) return
        setState({
          kind: 'ready',
          barName: me.bar.name,
          currency: me.bar.currency,
          orders: data.orders,
        })
        interval = setInterval(() => {
          void refresh()
        }, POLL_MS)
      } catch {
        if (!cancelled) {
          setState({ kind: 'error' })
        }
      }
    }

    void load()
    return () => {
      cancelled = true
      aliveRef.current = false
      if (interval !== undefined) {
        clearInterval(interval)
      }
    }
  }, [])

  function setBusy(orderId: string, busy: boolean) {
    if (busy) {
      busyRef.current.add(orderId)
    } else {
      busyRef.current.delete(orderId)
    }
    setBusyIds(new Set(busyRef.current))
  }

  async function updateStatus(orderId: string, target: string) {
    if (busyRef.current.has(orderId)) return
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
        setState({ kind: 'signed-out' })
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
        <p className="queue-status-text">Loading queue…</p>
      </main>
    )
  }
  if (state.kind === 'signed-out') {
    return (
      <main className="staff-queue">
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
        <p className="queue-alert" role="alert">
          Could not load queue
        </p>
      </main>
    )
  }

  return (
    <main className="staff-queue">
      <header className="queue-header">
        <h1>Order queue</h1>
        {state.barName && <p className="queue-bar-name">{state.barName}</p>}
      </header>
      {actionError && (
        <p className="queue-alert" role="alert">
          {actionError}
        </p>
      )}
      {state.orders.length === 0 ? (
        <p className="queue-empty">No active orders</p>
      ) : (
        <ul className="queue-list">
          {state.orders.map((order) => {
            const actions = ACTIONS[order.status] ?? []
            const busy = busyIds.has(order.id)
            return (
              <li key={order.id} className="queue-card">
                <div className="queue-card-header">
                  <div>
                    <h2>{order.guest_name || 'Guest'}</h2>
                    <time dateTime={order.created_at}>{formatTime(order.created_at)}</time>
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
                        {item.note && <span className="queue-item-note">{item.note}</span>}
                      </li>
                    ))}
                  </ul>
                )}
                {order.note && <p className="queue-note">{order.note}</p>}
                <p className="queue-total">
                  Total: {formatPrice(order.total_cents, state.currency)}
                </p>
                {actions.length > 0 && (
                  <div className="queue-actions">
                    {actions.map((action) => (
                      <button
                        key={action.target}
                        type="button"
                        className={action.target === 'cancelled' ? 'queue-cancel' : undefined}
                        disabled={busy}
                        onClick={() => void updateStatus(order.id, action.target)}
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
