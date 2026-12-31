import { useCallback, useEffect, useRef, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { adminLoginPath } from '../adminLoginRedirect'
import PayLink from '../PayLink'
import {
  formatMoney,
  normalizeMoneyMode,
  paymentStateLabel,
  paymentStatusLabel,
} from '../money'
import type { MoneyMode } from '../money'
import { usePageTitle } from '../usePageTitle'
import './AdminOrdersPage.css'

export const path = '/admin/orders'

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
  payment_action?: {
    action: string
    reason: string
    actor_role: string
    created_at: string
  } | null
  note: string
  created_at: string
  updated_at: string
  items: OrderItem[]
}

type OrdersResponse = {
  orders: Order[]
  total: number
  limit: number
  offset: number
}

type Bar = {
  id: string
  slug: string
  name: string
  tagline: string
  currency: string
  payments_enabled: boolean
}

type AdminTable = {
  id: string
  label: string
  is_active?: boolean
}

const PAGE_SIZE = 20

const STATUSES = ['pending', 'accepted', 'preparing', 'ready', 'served', 'cancelled']

function capitalize(value: string): string {
  return value.charAt(0).toUpperCase() + value.slice(1)
}

function formatTime(timestamp: string): string {
  const date = new Date(timestamp)
  return Number.isNaN(date.getTime()) ? timestamp : date.toLocaleString()
}

const LOCAL_DATE_RE = /^(\d{4})-(\d{2})-(\d{2})$/

type LocalDateParts = { year: number; month: number; day: number }

function parseLocalDate(value: string): LocalDateParts | null {
  const match = LOCAL_DATE_RE.exec(value)
  if (match === null) {
    return null
  }
  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  const date = new Date(year, month - 1, day)
  if (
    date.getFullYear() !== year ||
    date.getMonth() !== month - 1 ||
    date.getDate() !== day
  ) {
    return null
  }
  return { year, month, day }
}

function localDateToUtcBound(value: string, endOfDay: boolean): string {
  const parsed = parseLocalDate(value)
  if (parsed === null) {
    return value
  }
  const date = new Date(
    parsed.year,
    parsed.month - 1,
    parsed.day,
    endOfDay ? 23 : 0,
    endOfDay ? 59 : 0,
    endOfDay ? 59 : 0,
  )
  return date.toISOString().replace(/\.\d{3}Z$/, 'Z')
}

type Filters = {
  status: string
  from: string
  to: string
  table: string
  search: string
}

function hasInvalidDateFilter(filters: Filters): boolean {
  return (
    (filters.from !== '' && parseLocalDate(filters.from) === null) ||
    (filters.to !== '' && parseLocalDate(filters.to) === null)
  )
}

function ordersQuery(filters: Filters, offset: number): URLSearchParams {
  const params = new URLSearchParams({
    limit: String(PAGE_SIZE),
    offset: String(offset),
  })
  if (filters.status) {
    params.set('status', filters.status)
  }
  if (filters.from) {
    params.set('start', localDateToUtcBound(filters.from, false))
  }
  if (filters.to) {
    params.set('end', localDateToUtcBound(filters.to, true))
  }
  if (filters.table) {
    params.set('table_id', filters.table)
  }
  const search = filters.search.trim()
  if (search) {
    params.set('guest_name', search)
  }
  return params
}

async function fetchTables(): Promise<AdminTable[]> {
  try {
    const response = await fetch('/api/admin/tables')
    if (!response.ok) {
      return []
    }
    const data = (await response.json()) as { tables?: unknown }
    if (!Array.isArray(data.tables)) {
      return []
    }
    return data.tables.filter((table): table is AdminTable => {
      if (typeof table !== 'object' || table === null) {
        return false
      }
      const record = table as Record<string, unknown>
      return typeof record.id === 'string' && typeof record.label === 'string'
    })
  } catch {
    return []
  }
}

type FirstPageResult =
  | { kind: 'unauthorized' }
  | { kind: 'invalid' }
  | { kind: 'error' }
  | {
      kind: 'ok'
      orders: Order[]
      total: number
      bar: Bar | null
      tables: AdminTable[] | null
    }

async function fetchFirstPage(filters: Filters, includeBar: boolean): Promise<FirstPageResult> {
  try {
    const params = ordersQuery(filters, 0)
    const ordersPromise = fetch(`/api/admin/orders?${params.toString()}`)
    const barPromise = includeBar ? fetch('/api/admin/bar') : null
    const tablesPromise = includeBar ? fetchTables() : null
    const [ordersResponse, barResponse, tables] = await Promise.all([
      ordersPromise,
      barPromise,
      tablesPromise,
    ])
    if (ordersResponse.status === 401 || barResponse?.status === 401) {
      return { kind: 'unauthorized' }
    }
    if (ordersResponse.status === 422) {
      return { kind: 'invalid' }
    }
    if (!ordersResponse.ok || (barResponse !== null && !barResponse.ok)) {
      return { kind: 'error' }
    }
    const data = (await ordersResponse.json()) as OrdersResponse
    const barData = barResponse !== null ? ((await barResponse.json()) as Bar) : null
    return { kind: 'ok', orders: data.orders, total: data.total, bar: barData, tables }
  } catch {
    return { kind: 'error' }
  }
}

export default function AdminOrdersPage() {
  usePageTitle('Order history')
  const navigate = useNavigate()
  const location = useLocation()
  const [bar, setBar] = useState<Bar | null>(null)
  const [tables, setTables] = useState<AdminTable[]>([])
  const [orders, setOrders] = useState<Order[]>([])
  const [total, setTotal] = useState(0)
  const [offset, setOffset] = useState(0)
  const [loading, setLoading] = useState(true)
  const [statusFilter, setStatusFilter] = useState('')
  const [tableFilter, setTableFilter] = useState('')
  const [searchFilter, setSearchFilter] = useState('')
  const [fromDate, setFromDate] = useState('')
  const [toDate, setToDate] = useState('')
  const [error, setError] = useState<'load' | 'more' | 'range' | 'format' | null>(null)
  const aliveRef = useRef(true)
  const requestRef = useRef(0)

  const loadFirstPage = useCallback(
    async (filters: Filters, includeBar: boolean) => {
      const requestId = ++requestRef.current
      setLoading(true)
      setError(null)
      setOrders([])
      setTotal(0)
      setOffset(0)
      if (hasInvalidDateFilter(filters)) {
        setError('format')
        setLoading(false)
        return
      }
      const result = await fetchFirstPage(filters, includeBar)
      if (!aliveRef.current || requestId !== requestRef.current) return
      if (result.kind === 'unauthorized') {
        navigate(adminLoginPath(location.pathname), { replace: true })
        return
      }
      if (result.kind === 'invalid') {
        setError('range')
        setLoading(false)
        return
      }
      if (result.kind === 'error') {
        setError('load')
        setLoading(false)
        return
      }
      if (result.bar !== null) {
        setBar(result.bar)
      }
      if (result.tables !== null) {
        setTables(result.tables)
      }
      setOrders(result.orders)
      setTotal(result.total)
      setOffset(result.orders.length)
      setLoading(false)
    },
    [navigate, location.pathname],
  )

  useEffect(() => {
    aliveRef.current = true
    const requestId = ++requestRef.current
    void fetchFirstPage({ status: '', from: '', to: '', table: '', search: '' }, true).then((result) => {
      if (!aliveRef.current || requestId !== requestRef.current) return
      if (result.kind === 'unauthorized') {
        navigate(adminLoginPath(location.pathname), { replace: true })
        return
      }
      if (result.kind === 'invalid') {
        setError('range')
        setLoading(false)
        return
      }
      if (result.kind === 'error') {
        setError('load')
        setLoading(false)
        return
      }
      if (result.bar !== null) {
        setBar(result.bar)
      }
      if (result.tables !== null) {
        setTables(result.tables)
      }
      setOrders(result.orders)
      setTotal(result.total)
      setOffset(result.orders.length)
      setLoading(false)
    })
    return () => {
      aliveRef.current = false
      requestRef.current += 1
    }
  }, [navigate, location.pathname])

  function retryLoad() {
    void loadFirstPage(
      { status: statusFilter, from: fromDate, to: toDate, table: tableFilter, search: searchFilter },
      bar === null,
    )
  }

  function handleFilterChange(value: string) {
    setStatusFilter(value)
    void loadFirstPage(
      { status: value, from: fromDate, to: toDate, table: tableFilter, search: searchFilter },
      false,
    )
  }

  function handleSearchChange(value: string) {
    setSearchFilter(value)
    void loadFirstPage(
      { status: statusFilter, from: fromDate, to: toDate, table: tableFilter, search: value },
      false,
    )
  }

  function handleTableChange(value: string) {
    setTableFilter(value)
    void loadFirstPage(
      { status: statusFilter, from: fromDate, to: toDate, table: value, search: searchFilter },
      false,
    )
  }

  function handleFromChange(value: string) {
    setFromDate(value)
    void loadFirstPage(
      { status: statusFilter, from: value, to: toDate, table: tableFilter, search: searchFilter },
      false,
    )
  }

  function handleToChange(value: string) {
    setToDate(value)
    void loadFirstPage(
      { status: statusFilter, from: fromDate, to: value, table: tableFilter, search: searchFilter },
      false,
    )
  }

  function handleClearDates() {
    setFromDate('')
    setToDate('')
    void loadFirstPage(
      { status: statusFilter, from: '', to: '', table: tableFilter, search: searchFilter },
      false,
    )
  }

  async function handleLoadMore() {
    if (loading) return
    if (
      hasInvalidDateFilter({
        status: statusFilter,
        from: fromDate,
        to: toDate,
        table: tableFilter,
        search: searchFilter,
      })
    )
      return
    const requestId = ++requestRef.current
    setLoading(true)
    setError(null)
    try {
      const params = ordersQuery(
        { status: statusFilter, from: fromDate, to: toDate, table: tableFilter, search: searchFilter },
        offset,
      )
      const response = await fetch(`/api/admin/orders?${params.toString()}`)
      if (!aliveRef.current || requestId !== requestRef.current) return
      if (response.status === 401) {
        navigate(adminLoginPath(location.pathname), { replace: true })
        return
      }
      if (!response.ok) {
        setError('more')
        setLoading(false)
        return
      }
      const data = (await response.json()) as OrdersResponse
      if (!aliveRef.current || requestId !== requestRef.current) return
      setOrders((current) => [...current, ...data.orders])
      setTotal(data.total)
      setOffset((current) => current + data.orders.length)
      setLoading(false)
    } catch {
      if (!aliveRef.current || requestId !== requestRef.current) return
      setError('more')
      setLoading(false)
    }
  }

  const currency = bar?.currency ?? 'USD'
  const showCount =
    orders.length > 0 ||
    (!loading &&
      error !== 'load' &&
      error !== 'range' &&
      error !== 'format' &&
      bar !== null)
  const hasDateFilter = fromDate !== '' || toDate !== ''
  const emptyMessage =
    tableFilter !== ''
      ? 'No orders for this table.'
      : statusFilter !== ''
        ? 'No orders with this status.'
        : hasDateFilter
          ? 'No orders in this date range.'
          : searchFilter.trim() !== ''
            ? 'No orders match this search.'
            : 'No orders yet.'

  return (
    <main className="admin-orders">
      <p className="back-link">
        <Link to="/admin">Back to admin</Link>
      </p>
      <h1>Order history</h1>
      {bar !== null && <p className="bar-name">{bar.name}</p>}

      {bar !== null && (
        <div className="order-filters">
          <div className="filter-field">
            <label htmlFor="order-status">Status</label>
            <select
              id="order-status"
              value={statusFilter}
              onChange={(event) => handleFilterChange(event.target.value)}
            >
              <option value="">All statuses</option>
              {STATUSES.map((status) => (
                <option key={status} value={status}>
                  {capitalize(status)}
                </option>
              ))}
            </select>
          </div>
          <div className="filter-field">
            <label htmlFor="order-guest">Guest name</label>
            <input
              id="order-guest"
              type="search"
              placeholder="Search guest name"
              maxLength={100}
              autoComplete="off"
              value={searchFilter}
              onChange={(event) => handleSearchChange(event.target.value)}
            />
          </div>
          <div className="filter-field">
            <label htmlFor="order-table">Table</label>
            <select
              id="order-table"
              value={tableFilter}
              onChange={(event) => handleTableChange(event.target.value)}
            >
              <option value="">All tables</option>
              <option value="walkup">Walk-up / unassigned</option>
              {tables.map((table) => (
                <option key={table.id} value={table.id}>
                  Table {table.label}
                </option>
              ))}
            </select>
          </div>
          <div className="filter-field">
            <label htmlFor="order-from">From</label>
            <input
              id="order-from"
              type="text"
              placeholder="YYYY-MM-DD"
              autoComplete="off"
              value={fromDate}
              onChange={(event) => handleFromChange(event.target.value)}
            />
          </div>
          <div className="filter-field">
            <label htmlFor="order-to">To</label>
            <input
              id="order-to"
              type="text"
              placeholder="YYYY-MM-DD"
              autoComplete="off"
              value={toDate}
              onChange={(event) => handleToChange(event.target.value)}
            />
          </div>
          <p className="filter-hint">Dates use your local time.</p>
          {hasDateFilter && (
            <button type="button" className="clear-dates" onClick={handleClearDates}>
              Clear dates
            </button>
          )}
        </div>
      )}

      {error === 'load' && (
        <div className="load-error">
          <p role="alert">Could not load orders</p>
          <button type="button" onClick={retryLoad}>
            Retry
          </button>
        </div>
      )}

      {error === 'range' && (
        <p className="error" role="alert">
          Start date must be on or before end date.
        </p>
      )}

      {error === 'format' && (
        <p className="error" role="alert">
          Dates must use YYYY-MM-DD format.
        </p>
      )}

      {error === 'more' && (
        <p className="error" role="alert">
          Could not load more orders
        </p>
      )}

      {loading && orders.length === 0 && <p className="loading">Loading orders…</p>}

      {showCount && (
        <p className="count">
          Showing {orders.length} of {total} orders
        </p>
      )}

      {!loading &&
        error !== 'load' &&
        error !== 'range' &&
        error !== 'format' &&
        bar !== null &&
        orders.length === 0 &&
        total === 0 && <p className="empty">{emptyMessage}</p>}

      {orders.length > 0 && (
        <>
          <ul aria-label="Orders" className="order-list">
            {orders.map((order) => {
              const orderCurrency = order.currency || currency
              const orderMode = normalizeMoneyMode(order.price_exponent_mode)
              return (
              <li key={order.id} className="order-row">
                <details className="order-details">
                  <summary>
                    <span className="guest-name">{order.guest_name || 'Guest'}</span>
                    {order.table_label && (
                      <span className="table-badge">Table {order.table_label}</span>
                    )}
                    <span className={`status-badge status-${order.status}`}>
                      {capitalize(order.status)}
                    </span>
                    <span className="order-total">
                      {formatMoney(order.total_cents, orderCurrency, { mode: orderMode })}
                    </span>
                    <span className="payment-status">
                      {paymentStatusLabel(order.payment_status)}
                    </span>
                    <time dateTime={order.created_at}>{formatTime(order.created_at)}</time>
                    <span className="details-hint" aria-hidden="true">
                      <span className="details-chevron">▸</span>
                      <span className="details-hint-show">Show items</span>
                      <span className="details-hint-hide">Hide items</span>
                    </span>
                  </summary>
                  <div className="order-body">
                    <ul className="order-items">
                      {order.items.map((item) => (
                        <li key={item.id} className="order-item">
                          <span className="item-name">{item.drink_name}</span>
                          <span className="item-qty">× {item.quantity}</span>
                          <span className="item-total">
                            {formatMoney(item.unit_price_cents * item.quantity, orderCurrency, {
                              mode: orderMode,
                            })}
                          </span>
                          {item.note !== '' && (
                            <span className="item-note">Note: {item.note}</span>
                          )}
                        </li>
                      ))}
                    </ul>
                    {order.payment_state && (
                      <p className="order-payment-state">
                        {paymentStateLabel(order.payment_state)}
                      </p>
                    )}
                    {order.payment_action && (
                      <>
                        <p className="order-action-meta">
                          {order.payment_action.action === 'comp' ? 'Comped' : 'Voided'} by{' '}
                          {order.payment_action.actor_role} ·{' '}
                          <time dateTime={order.payment_action.created_at}>
                            {formatTime(order.payment_action.created_at)}
                          </time>
                        </p>
                        {order.payment_action.reason.trim() !== '' && (
                          <p className="order-action-reason">
                            {order.payment_action.action === 'comp' ? 'Comp' : 'Void'} reason:{' '}
                            {order.payment_action.reason}
                          </p>
                        )}
                      </>
                    )}
                    {order.checkout_url && (
                      <PayLink
                        url={order.checkout_url}
                        expiresAt={order.expires_at}
                        showQr={false}
                      />
                    )}
                    {order.note !== '' && <p className="order-note">Note: {order.note}</p>}
                    <dl className="order-times">
                      <div>
                        <dt>Created</dt>
                        <dd>
                          <time dateTime={order.created_at}>{formatTime(order.created_at)}</time>
                        </dd>
                      </div>
                      <div>
                        <dt>Updated</dt>
                        <dd>
                          <time dateTime={order.updated_at}>{formatTime(order.updated_at)}</time>
                        </dd>
                      </div>
                    </dl>
                  </div>
                </details>
              </li>
              )
            })}
          </ul>
          {orders.length < total && (
            <button
              type="button"
              className="load-more"
              disabled={loading}
              onClick={() => void handleLoadMore()}
            >
              Load more
            </button>
          )}
        </>
      )}
    </main>
  )
}
