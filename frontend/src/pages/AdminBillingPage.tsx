import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { adminLoginPath } from '../adminLoginRedirect'
import {
  currencyExponent,
  formatMoney,
  moneyInputStep,
  normalizeMoneyMode,
  parseMoneyToMinorUnits,
} from '../money'
import type { MoneyMode } from '../money'
import { usePageTitle } from '../usePageTitle'
import './AdminBillingPage.css'

export const path = '/admin/payments'

const REVIEW_DETAIL_LIMIT = 500

type Bar = {
  id: string
  slug: string
  name: string
  tagline: string
  currency: string
  payments_enabled: boolean
  price_exponent_mode: MoneyMode | string
  payments_configured: boolean
  price_reentry_pending: boolean
  price_reentry_at: string | null
  menu_version: number
  menu_digest: string
}

type Drink = {
  id: string
  name: string
  price_cents: number
}

type Review = {
  id: string
  order_id: string | null
  payment_session_id: string | null
  source: string
  reason: string
  detail: string
  resolution_status: string
  created_at: string
  resolved_at: string | null
}

type ReviewFilter = 'open' | 'resolved' | 'ignored' | 'all'

type LoadStatus = 'loading' | 'error' | 'ready'

function capitalize(value: string): string {
  return value.charAt(0).toUpperCase() + value.slice(1)
}

function formatTime(timestamp: string): string {
  const date = new Date(timestamp)
  return Number.isNaN(date.getTime()) ? timestamp : date.toLocaleString()
}

async function responseDetail(response: Response, fallback: string): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown }
    if (typeof body.detail === 'string' && body.detail.trim() !== '') {
      return body.detail
    }
  } catch {
    // Keep the generic message when the error body is not JSON.
  }
  return fallback
}

function needsPriceReentry(bar: Bar): boolean {
  return (
    bar.price_reentry_pending ||
    (bar.price_exponent_mode !== 'minor_units' &&
      currencyExponent(bar.currency) === 0)
  )
}

function isStaleConflict(detail: string): boolean {
  return /stale|changed during price re-entry|modified concurrently/i.test(detail)
}

export default function AdminBillingPage() {
  usePageTitle('Payments')
  const navigate = useNavigate()
  const location = useLocation()
  const [barStatus, setBarStatus] = useState<LoadStatus>('loading')
  const [bar, setBar] = useState<Bar | null>(null)
  const [loadAttempt, setLoadAttempt] = useState(0)

  const [drinks, setDrinks] = useState<Drink[]>([])
  const [drinksError, setDrinksError] = useState(false)
  const [reentryOpen, setReentryOpen] = useState(false)
  const [prices, setPrices] = useState<Record<string, string>>({})
  const [reentryBusy, setReentryBusy] = useState(false)
  const [reentryError, setReentryError] = useState<string | null>(null)
  const [reentryNotice, setReentryNotice] = useState<string | null>(null)

  const [toggleBusy, setToggleBusy] = useState(false)
  const [toggleError, setToggleError] = useState<string | null>(null)

  const [reviewFilter, setReviewFilter] = useState<ReviewFilter>('open')
  const [reviewsStatus, setReviewsStatus] = useState<LoadStatus>('loading')
  const [reviews, setReviews] = useState<Review[]>([])
  const [reviewError, setReviewError] = useState<string | null>(null)
  const [reviewBusyId, setReviewBusyId] = useState<string | null>(null)
  const [reviewsAttempt, setReviewsAttempt] = useState(0)

  useEffect(() => {
    let active = true

    async function load() {
      try {
        const [barRes, drinksRes] = await Promise.all([
          fetch('/api/admin/bar'),
          fetch('/api/staff/menu/drinks'),
        ])
        if (!active) return
        if (barRes.status === 401 || drinksRes.status === 401) {
          navigate(adminLoginPath(location.pathname), { replace: true })
          return
        }
        if (!barRes.ok) {
          setBarStatus('error')
          return
        }
        const loadedBar = (await barRes.json()) as Bar
        if (!active) return
        setBar(loadedBar)
        setReentryOpen(needsPriceReentry(loadedBar))
        if (drinksRes.ok) {
          const drinksBody = (await drinksRes.json()) as { drinks: Drink[] }
          if (!active) return
          setDrinks(drinksBody.drinks ?? [])
          setDrinksError(false)
        } else {
          setDrinksError(true)
        }
        setBarStatus('ready')
      } catch {
        if (active) setBarStatus('error')
      }
    }

    void load()
    return () => {
      active = false
    }
  }, [navigate, location.pathname, loadAttempt])

  useEffect(() => {
    let active = true
    const url =
      reviewFilter === 'all'
        ? '/api/admin/payment-reviews'
        : `/api/admin/payment-reviews?status=${reviewFilter}`
    fetch(url)
      .then(async (response) => {
        if (!active) return
        if (response.status === 401) {
          navigate(adminLoginPath(location.pathname), { replace: true })
          return
        }
        if (!response.ok) {
          setReviewsStatus('error')
          return
        }
        const data = (await response.json()) as { payment_reviews: Review[] }
        if (!active) return
        setReviews(data.payment_reviews ?? [])
        setReviewsStatus('ready')
      })
      .catch(() => {
        if (active) setReviewsStatus('error')
      })
    return () => {
      active = false
    }
  }, [reviewFilter, reviewsAttempt, navigate, location.pathname])

  async function refreshBarAndMenu(): Promise<Bar | null> {
    try {
      const [barRes, drinksRes] = await Promise.all([
        fetch('/api/admin/bar'),
        fetch('/api/staff/menu/drinks'),
      ])
      if (barRes.status === 401 || drinksRes.status === 401) {
        navigate(adminLoginPath(location.pathname), { replace: true })
        return null
      }
      if (!barRes.ok) return null
      const updated = (await barRes.json()) as Bar
      setBar(updated)
      if (drinksRes.ok) {
        const body = (await drinksRes.json()) as { drinks: Drink[] }
        setDrinks(body.drinks ?? [])
        setDrinksError(false)
      } else {
        setDrinksError(true)
      }
      return updated
    } catch {
      return null
    }
  }

  async function handleTogglePayments() {
    if (bar === null || toggleBusy) return
    setToggleBusy(true)
    setToggleError(null)
    try {
      const response = await fetch('/api/admin/bar', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ payments_enabled: !bar.payments_enabled }),
      })
      if (response.status === 401) {
        navigate(adminLoginPath(location.pathname), { replace: true })
        return
      }
      if (!response.ok) {
        const detail = await responseDetail(response, 'Could not update payments.')
        if (response.status === 409 && /concurrently/i.test(detail)) {
          await refreshBarAndMenu()
        }
        setToggleError(detail)
        return
      }
      setBar((await response.json()) as Bar)
    } catch {
      setToggleError('Could not update payments.')
    } finally {
      setToggleBusy(false)
    }
  }

  function editPrice(drinkId: string, value: string) {
    setPrices((current) => ({ ...current, [drinkId]: value }))
    setReentryError(null)
    setReentryNotice(null)
  }

  function handleReentryCancel() {
    if (reentryBusy) return
    setReentryOpen(false)
    setPrices({})
    setReentryError(null)
    setReentryNotice(null)
  }

  async function handleReentrySubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (bar === null || reentryBusy) return
    setReentryError(null)
    setReentryNotice(null)
    const manifest: { drink_id: string; price_cents: number }[] = []
    for (const drink of drinks) {
      const parsed = parseMoneyToMinorUnits(prices[drink.id] ?? '', bar.currency, {
        mode: 'minor_units',
      })
      if (parsed === null) {
        setReentryError(`Enter a valid price for ${drink.name}.`)
        return
      }
      manifest.push({ drink_id: drink.id, price_cents: parsed })
    }
    setReentryBusy(true)
    try {
      const response = await fetch('/api/admin/bar/price-reentry', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          currency: bar.currency,
          base_menu_version: bar.menu_version,
          base_menu_digest: bar.menu_digest,
          prices: manifest,
        }),
      })
      if (response.status === 401) {
        navigate(adminLoginPath(location.pathname), { replace: true })
        return
      }
      if (!response.ok) {
        const detail = await responseDetail(response, 'Could not save menu prices.')
        if (response.status === 409 && isStaleConflict(detail)) {
          const refreshed = await refreshBarAndMenu()
          setReentryError(
            refreshed === null
              ? 'Menu changed while you were entering prices. Reload the page and try again.'
              : 'Menu changed while you were entering prices. Prices were reloaded — review and submit again to confirm.',
          )
        } else {
          if (response.status === 409) {
            await refreshBarAndMenu()
          }
          setReentryError(detail)
        }
        return
      }
      const updated = (await response.json()) as Bar
      setBar(updated)
      setReentryNotice('Prices saved. Your menu prices are now updated.')
      setReentryOpen(false)
      setPrices({})
      await refreshBarAndMenu()
    } catch {
      setReentryError('Could not save menu prices.')
    } finally {
      setReentryBusy(false)
    }
  }

  async function updateReview(reviewId: string, resolution: 'resolved' | 'ignored') {
    if (reviewBusyId !== null) return
    setReviewBusyId(reviewId)
    setReviewError(null)
    try {
      const response = await fetch(
        `/api/admin/payment-reviews/${encodeURIComponent(reviewId)}`,
        {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ resolution_status: resolution }),
        },
      )
      if (response.status === 401) {
        navigate(adminLoginPath(location.pathname), { replace: true })
        return
      }
      if (!response.ok) {
        const detail = await responseDetail(response, 'Could not update payment review.')
        setReviewError(detail)
        if (response.status === 404) {
          setReviewsStatus('loading')
          setReviewsAttempt((attempt) => attempt + 1)
        }
        return
      }
      const updated = (await response.json()) as Review
      setReviews((current) => {
        if (reviewFilter !== 'all' && updated.resolution_status !== reviewFilter) {
          return current.filter((review) => review.id !== updated.id)
        }
        return current.map((review) => (review.id === updated.id ? updated : review))
      })
    } catch {
      setReviewError('Could not update payment review.')
    } finally {
      setReviewBusyId(null)
    }
  }

  if (barStatus === 'loading') {
    return (
      <main className="admin-payments">
        <p className="back-link">
          <Link to="/admin">Back to admin</Link>
        </p>
        <h1>Payments</h1>
        <p className="loading">Loading payment settings…</p>
      </main>
    )
  }

  if (barStatus === 'error' || bar === null) {
    return (
      <main className="admin-payments">
        <p className="back-link">
          <Link to="/admin">Back to admin</Link>
        </p>
        <h1>Payments</h1>
        <div className="load-error">
          <p role="alert">Could not load payment settings</p>
          <button
            type="button"
            onClick={() => {
              setToggleError(null)
              setBarStatus('loading')
              setLoadAttempt((attempt) => attempt + 1)
            }}
          >
            Retry
          </button>
        </div>
      </main>
    )
  }

  const mode = normalizeMoneyMode(bar.price_exponent_mode)
  const exponent = currencyExponent(bar.currency)
  const supportedCurrency = exponent !== null
  const reentryRequired = needsPriceReentry(bar)
  const zeroDecimalLegacy =
    supportedCurrency && mode !== 'minor_units' && exponent === 0
  const priceExample = exponent === 0 ? '500' : '12.50'

  return (
    <main className="admin-payments">
      <p className="back-link">
        <Link to="/admin">Back to admin</Link>
      </p>
      <h1>Payments</h1>
      <p className="payments-bar-name">{bar.name}</p>

      <section className="payments-settings" aria-labelledby="payments-settings-heading">
        <h2 id="payments-settings-heading">Payment settings</h2>
        <dl className="payments-facts">
          <div>
            <dt>Status</dt>
            <dd>{bar.payments_enabled ? 'Enabled' : 'Disabled'}</dd>
          </div>
          <div>
            <dt>Provider</dt>
            <dd>{bar.payments_configured ? 'Configured' : 'Not configured'}</dd>
          </div>
          <div>
            <dt>Currency</dt>
            <dd>{bar.currency}</dd>
          </div>
          <div>
            <dt>Price display</dt>
            <dd>{mode === 'minor_units' ? 'Updated for payments' : 'Standard'}</dd>
          </div>
          <div>
            <dt>Price re-entry</dt>
            <dd>
              {reentryRequired
                ? 'Needed'
                : mode === 'minor_units'
                  ? 'Done'
                  : 'Not needed'}
            </dd>
          </div>
        </dl>

        {!supportedCurrency && (
          <p className="payments-warning" role="note">
            Currency {bar.currency} is not supported for payments. Change it in{' '}
            <Link to="/admin/settings">Restaurant settings</Link> before enabling payments.
          </p>
        )}
        {bar.price_reentry_pending && (
          <p className="payments-warning" role="note">
            Price re-entry is required before enabling payments. Enter every menu item&apos;s
            price below.
          </p>
        )}
        {zeroDecimalLegacy && !bar.price_reentry_pending && (
          <p className="payments-warning" role="note">
            {bar.currency} prices use whole numbers, so your menu prices need to be re-entered
            before enabling payments. Enter every menu item&apos;s price below.
          </p>
        )}
        {!bar.payments_configured && (
          <p className="payments-warning" role="note">
            The payment provider is not configured in this environment. Enabling payments
            will be rejected until it is configured.
          </p>
        )}

        {toggleError && (
          <p className="payments-error" role="alert">
            {toggleError}
          </p>
        )}
        <div className="payments-toggle-row">
          <button
            type="button"
            disabled={toggleBusy}
            onClick={() => void handleTogglePayments()}
          >
            {toggleBusy
              ? 'Saving…'
              : bar.payments_enabled
                ? 'Disable payments'
                : 'Enable payments'}
          </button>
          <Link to="/admin/settings">Edit restaurant settings</Link>
        </div>
      </section>

      <section className="payments-reentry" aria-labelledby="reentry-heading">
        <div className="section-head">
          <h2 id="reentry-heading">Price re-entry</h2>
          {!reentryOpen && (
            <button type="button" onClick={() => setReentryOpen(true)}>
              {reentryRequired ? 'Re-enter menu prices' : 'Re-enter menu prices (optional)'}
            </button>
          )}
        </div>
        {reentryRequired ? (
          <p className="reentry-intro">
            Changing to a currency with a different number of decimal places (for example
            from US dollars to Japanese yen) means every menu price must be confirmed again.
            Completing this form updates how prices are stored; turning payments on or off
            never changes your prices.
          </p>
        ) : (
          <p className="reentry-intro">
            Re-entering prices is not needed for this bar. It is only needed after switching
            to a currency with a different number of decimal places (for example from US
            dollars to Japanese yen).
          </p>
        )}
        {reentryNotice && (
          <p className="payments-notice" role="status">
            {reentryNotice}
          </p>
        )}
        {reentryOpen && (
          <form className="reentry-form" onSubmit={handleReentrySubmit} noValidate>
            <p className="reentry-hint">
              Enter every menu item&apos;s price in {bar.currency} the way it should appear
              on the menu (for example {priceExample}).
            </p>
            {drinksError && (
              <p className="payments-error" role="alert">
                Could not load the menu. Reload the page to try again.
              </p>
            )}
            {drinks.length === 0 && !drinksError && (
              <p className="reentry-empty">No menu items to price yet.</p>
            )}
            {drinks.length > 0 && (
              <ul className="reentry-drinks">
                {drinks.map((drink) => {
                  const inputId = `reentry-price-${drink.id}`
                  return (
                    <li key={drink.id} className="reentry-drink">
                      <label htmlFor={inputId}>Price for {drink.name}</label>
                      <span className="reentry-current">
                        Current:{' '}
                        {formatMoney(drink.price_cents, bar.currency, { mode })}
                      </span>
                      <input
                        id={inputId}
                        type="number"
                        inputMode="decimal"
                        min="0"
                        step={moneyInputStep(bar.currency, { mode: 'minor_units' })}
                        value={prices[drink.id] ?? ''}
                        onChange={(event) => editPrice(drink.id, event.target.value)}
                      />
                    </li>
                  )
                })}
              </ul>
            )}
            {reentryError && (
              <p className="payments-error" role="alert">
                {reentryError}
              </p>
            )}
            <div className="reentry-actions">
              <button type="submit" disabled={reentryBusy}>
                {reentryBusy ? 'Saving prices…' : 'Save menu prices'}
              </button>
              <button
                type="button"
                className="secondary"
                disabled={reentryBusy}
                onClick={handleReentryCancel}
              >
                Cancel
              </button>
            </div>
          </form>
        )}
      </section>

      <section className="payments-reviews" id="reviews" aria-labelledby="reviews-heading">
        <h2 id="reviews-heading">Payment reviews</h2>
        <p className="reviews-digest">
          Open reviews flag captured-money or stuck-session cases for owner follow-up. Only
          bounded order and session ids are shown here; guest details and provider secrets
          are never included.
        </p>
        {reviewsStatus === 'ready' && (
          <p className="reviews-count" aria-live="polite">
            {reviewFilter === 'open'
              ? `${reviews.length} open review${reviews.length === 1 ? '' : 's'}`
              : `${reviews.length} review${reviews.length === 1 ? '' : 's'}`}
          </p>
        )}
        <div className="review-filter">
          <label htmlFor="review-status">Review status</label>
          <select
            id="review-status"
            value={reviewFilter}
            onChange={(event) => {
              setReviewError(null)
              setReviewsStatus('loading')
              setReviewFilter(event.target.value as ReviewFilter)
            }}
          >
            <option value="open">Open</option>
            <option value="resolved">Resolved</option>
            <option value="ignored">Ignored</option>
            <option value="all">All</option>
          </select>
        </div>
        {reviewsStatus === 'loading' && <p className="loading">Loading payment reviews…</p>}
        {reviewsStatus === 'error' && (
          <div className="load-error">
            <p role="alert">Could not load payment reviews</p>
            <button
              type="button"
              onClick={() => {
                setReviewsStatus('loading')
                setReviewsAttempt((attempt) => attempt + 1)
              }}
            >
              Retry
            </button>
          </div>
        )}
        {reviewError && (
          <p className="payments-error" role="alert">
            {reviewError}
          </p>
        )}
        {reviewsStatus === 'ready' && reviews.length === 0 && (
          <p className="reviews-empty">
            {reviewFilter === 'open'
              ? 'No open payment reviews.'
              : 'No payment reviews with this status.'}
          </p>
        )}
        {reviewsStatus === 'ready' && reviews.length > 0 && (
          <ul className="review-list" aria-label="Payment reviews">
            {reviews.map((review) => (
              <li key={review.id} className="review-card">
                <div className="review-card-head">
                  <span className={`review-status review-status-${review.resolution_status}`}>
                    {capitalize(review.resolution_status)}
                  </span>
                  <time dateTime={review.created_at}>{formatTime(review.created_at)}</time>
                </div>
                <dl className="review-facts">
                  <div>
                    <dt>Source</dt>
                    <dd>{review.source}</dd>
                  </div>
                  <div>
                    <dt>Reason</dt>
                    <dd>{review.reason}</dd>
                  </div>
                  <div>
                    <dt>Order</dt>
                    <dd>{review.order_id ?? '—'}</dd>
                  </div>
                  <div>
                    <dt>Session</dt>
                    <dd>{review.payment_session_id ?? '—'}</dd>
                  </div>
                </dl>
                {review.detail !== '' && (
                  <p className="review-detail">
                    {review.detail.slice(0, REVIEW_DETAIL_LIMIT)}
                  </p>
                )}
                {review.resolved_at && (
                  <p className="review-resolved-at">
                    Updated <time dateTime={review.resolved_at}>{formatTime(review.resolved_at)}</time>
                  </p>
                )}
                {review.resolution_status === 'open' && (
                  <div className="review-actions">
                    <button
                      type="button"
                      disabled={reviewBusyId === review.id}
                      onClick={() => void updateReview(review.id, 'resolved')}
                    >
                      Resolve
                    </button>
                    <button
                      type="button"
                      className="secondary"
                      disabled={reviewBusyId === review.id}
                      onClick={() => void updateReview(review.id, 'ignored')}
                    >
                      Ignore
                    </button>
                  </div>
                )}
              </li>
            ))}
          </ul>
        )}
      </section>
    </main>
  )
}
