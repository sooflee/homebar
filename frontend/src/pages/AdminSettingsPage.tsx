import { useEffect, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { adminLoginPath } from '../adminLoginRedirect'
import { currencyExponent } from '../money'
import { usePageTitle } from '../usePageTitle'
import './AdminSettingsPage.css'

export const path = '/admin/settings'

type Bar = {
  id: string
  slug: string
  name: string
  tagline: string
  currency: string
  payments_enabled: boolean
}

type LoadStatus = 'loading' | 'error' | 'ready'

type Feedback = { kind: 'success' } | { kind: 'error'; message: string }

async function fetchBar(): Promise<Bar | null> {
  const response = await fetch('/api/admin/bar')
  if (response.status === 401) {
    return null
  }
  if (!response.ok) {
    throw new Error('Could not load restaurant settings')
  }
  return (await response.json()) as Bar
}

function currencyWarning(
  saved: string,
  edited: string,
): 'unsupported' | 'cross-exponent' | null {
  const code = edited.trim().toUpperCase()
  if (!/^[A-Z]{3}$/.test(code) || code === saved.toUpperCase()) {
    return null
  }
  const newExponent = currencyExponent(code)
  if (newExponent === null) {
    return 'unsupported'
  }
  const savedExponent = currencyExponent(saved)
  if (savedExponent !== null && savedExponent !== newExponent) {
    return 'cross-exponent'
  }
  return null
}

export default function AdminSettingsPage() {
  usePageTitle('Restaurant settings')
  const navigate = useNavigate()
  const location = useLocation()
  const [status, setStatus] = useState<LoadStatus>('loading')
  const [bar, setBar] = useState<Bar | null>(null)
  const [name, setName] = useState('')
  const [tagline, setTagline] = useState('')
  const [slug, setSlug] = useState('')
  const [currency, setCurrency] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [feedback, setFeedback] = useState<Feedback | null>(null)

  useEffect(() => {
    let active = true
    fetchBar()
      .then((loaded) => {
        if (!active) return
        if (loaded === null) {
          navigate(adminLoginPath(location.pathname), { replace: true })
          return
        }
        applyBar(loaded)
        setStatus('ready')
      })
      .catch(() => {
        if (active) setStatus('error')
      })
    return () => {
      active = false
    }
  }, [navigate, location.pathname])

  function applyBar(loaded: Bar) {
    setBar(loaded)
    setName(loaded.name)
    setTagline(loaded.tagline)
    setSlug(loaded.slug)
    setCurrency(loaded.currency)
  }

  function retryLoad() {
    setStatus('loading')
    fetchBar()
      .then((loaded) => {
        if (loaded === null) {
          navigate(adminLoginPath(location.pathname), { replace: true })
          return
        }
        applyBar(loaded)
        setStatus('ready')
      })
      .catch(() => setStatus('error'))
  }

  function edit(setter: (value: string) => void, value: string) {
    setter(value)
    setFeedback(null)
  }

  async function handleSave(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting) return
    setSubmitting(true)
    setFeedback(null)
    try {
      const response = await fetch('/api/admin/bar', {
        method: 'PATCH',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name, tagline, slug: slug.trim(), currency }),
      })
      if (response.status === 401) {
        navigate(adminLoginPath(location.pathname), { replace: true })
        return
      }
      if (!response.ok) {
        let message = 'Could not save settings.'
        try {
          const body = (await response.json()) as { detail?: unknown }
          if (typeof body.detail === 'string') {
            message = body.detail
          }
        } catch {
          // Keep the generic message when the error body is not JSON.
        }
        setFeedback({ kind: 'error', message })
        return
      }
      const updated = (await response.json()) as Bar
      applyBar(updated)
      setFeedback({ kind: 'success' })
    } catch {
      setFeedback({ kind: 'error', message: 'Could not save settings.' })
    } finally {
      setSubmitting(false)
    }
  }

  return (
    <main className="admin-settings">
      <p className="back-link">
        <Link to="/admin">Back to admin</Link>
      </p>
      <h1>Restaurant settings</h1>

      {status === 'loading' && <p className="loading">Loading restaurant settings…</p>}

      {status === 'error' && (
        <div className="load-error">
          <p role="alert">Could not load restaurant settings</p>
          <button type="button" onClick={retryLoad}>
            Retry
          </button>
        </div>
      )}

      {status === 'ready' && bar !== null && (
        <>
          <form className="settings-form" onSubmit={handleSave} noValidate>
            <div className="field">
              <label htmlFor="settings-name">Name</label>
              <input
                id="settings-name"
                type="text"
                value={name}
                onChange={(event) => edit(setName, event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="settings-tagline">Tagline</label>
              <input
                id="settings-tagline"
                type="text"
                value={tagline}
                onChange={(event) => edit(setTagline, event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="settings-slug">Slug</label>
              <input
                id="settings-slug"
                type="text"
                value={slug}
                aria-describedby="settings-slug-hint"
                onChange={(event) => edit(setSlug, event.target.value)}
              />
              <p id="settings-slug-hint" className="field-hint">
                This is the end of your guest link and QR code; changing it breaks links already
                shared.
              </p>
              {slug.trim() !== bar.slug && feedback?.kind !== 'error' && (
                <p
                  id="settings-slug-change"
                  className="slug-change-warning"
                  aria-live="polite"
                  aria-atomic="true"
                >
                  {slug.trim() === ''
                    ? 'Enter a slug; links and QR codes already shared will stop working if the slug changes.'
                    : `Guest link will change from /b/${bar.slug} to /b/${slug.trim()}. Links and QR codes already shared will stop working after saving.`}
                </p>
              )}
            </div>
            <div className="field">
              <label htmlFor="settings-currency">Currency</label>
              <input
                id="settings-currency"
                type="text"
                value={currency}
                onChange={(event) => edit(setCurrency, event.target.value)}
              />
              {currencyWarning(bar.currency, currency) === 'unsupported' && (
                <p className="currency-change-warning" aria-live="polite">
                  {currency.trim().toUpperCase()} is not supported for payments. Choose JPY,
                  KRW, USD, EUR, GBP, CAD, AUD, or NZD.
                </p>
              )}
              {currencyWarning(bar.currency, currency) === 'cross-exponent' && (
                <p
                  id="settings-currency-change"
                  className="currency-change-warning"
                  aria-live="polite"
                >
                  Changing from {bar.currency} to {currency.trim().toUpperCase()} changes
                  the number of decimal places used for prices. After saving, you will need
                  to re-enter all menu prices before enabling payments.{' '}
                  <Link to="/admin/payments">Go to payments</Link>
                </p>
              )}
            </div>
            {feedback?.kind === 'error' && <p role="alert">{feedback.message}</p>}
            {feedback?.kind === 'success' && <p role="status">Settings saved.</p>}
            <button type="submit" disabled={submitting}>
              Save settings
            </button>
          </form>

          <section className="guest-link" aria-label="Guest link">
            <h2>Guest link</h2>
            <p>
              Guests open your menu at <code>/b/{bar.slug}</code>.
            </p>
            <Link to={`/b/${encodeURIComponent(bar.slug)}`}>View guest menu</Link>
          </section>
        </>
      )}
    </main>
  )
}
