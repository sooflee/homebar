import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { QRCodeSVG } from 'qrcode.react'
import { adminLoginPath } from '../adminLoginRedirect'
import { usePageTitle } from '../usePageTitle'
import '../HostAuth.css'
import './AdminPage.css'

export const path = '/admin'

type User = { id: string; email: string; role: string; bar_id: string }

type Bar = {
  id: string
  slug: string
  name: string
  tagline: string
  currency: string
  payments_enabled: boolean
}

type Me = { user: User; bar: Bar }

type State =
  | { status: 'loading' }
  | { status: 'error' }
  | { status: 'ready'; me: Me }

export default function AdminPage() {
  const navigate = useNavigate()
  const location = useLocation()
  const [state, setState] = useState<State>({ status: 'loading' })
  const [loadAttempt, setLoadAttempt] = useState(0)
  usePageTitle(state.status === 'error' ? 'Could not load admin' : 'Admin')
  const [loggingOut, setLoggingOut] = useState(false)
  const [copyStatus, setCopyStatus] = useState<'idle' | 'copied' | 'failed'>('idle')

  useEffect(() => {
    let active = true

    async function load() {
      try {
        const response = await fetch('/api/auth/me')
        if (!active) return
        if (response.status === 401) {
          navigate(adminLoginPath(location.pathname), { replace: true })
          return
        }
        if (!response.ok) {
          setState({ status: 'error' })
          return
        }
        const me = (await response.json()) as Me
        if (active) {
          setState({ status: 'ready', me })
        }
      } catch {
        if (active) {
          setState({ status: 'error' })
        }
      }
    }

    void load()
    return () => {
      active = false
    }
  }, [navigate, location.pathname, loadAttempt])

  function handleRetry() {
    setState({ status: 'loading' })
    setLoadAttempt((attempt) => attempt + 1)
  }

  async function handleLogout() {
    if (loggingOut) return
    setLoggingOut(true)
    try {
      await fetch('/api/auth/logout', { method: 'POST' })
    } catch {
      // Send the host back to login even if the request could not complete.
    }
    navigate('/login', { replace: true })
  }

  if (state.status === 'loading') {
    return (
      <main className="host-auth">
        <p className="host-auth-hint">Loading admin…</p>
      </main>
    )
  }

  if (state.status === 'error') {
    return (
      <main className="host-auth">
        <h1>Could not load admin</h1>
        <p className="host-auth-hint">We couldn&apos;t check your session. Please try again.</p>
        <p>
          <button type="button" className="admin-copy-button" onClick={handleRetry}>
            Retry
          </button>
        </p>
        <p>
          <Link to="/login">Back to log in</Link>
        </p>
      </main>
    )
  }

  const { user, bar } = state.me
  const guestPath = `/b/${encodeURIComponent(bar.slug)}`
  const guestUrl = `${window.location.origin}${guestPath}`

  async function handleCopy() {
    try {
      await navigator.clipboard.writeText(guestUrl)
      setCopyStatus('copied')
    } catch {
      setCopyStatus('failed')
    }
  }

  return (
    <main className="host-auth admin-home admin-dashboard">
      <p className="kicker">Host admin</p>
      <h1>{bar.name}</h1>
      <p className="admin-signed-in">Signed in as {user.email}</p>
      <p>
        <Link to={guestPath} className="admin-guest-link">
          View guest menu
        </Link>
      </p>
      <nav aria-label="Admin sections" className="admin-sections">
        <Link to="/admin/settings">Bar settings</Link>
        <Link to="/staff/menu">Menu management</Link>
        <Link to="/staff/queue">Order queue</Link>
        <Link to="/admin/orders">Order history</Link>
        <Link to="/admin/shift-codes">Shift codes</Link>
      </nav>
      <section
        className="admin-quick-start"
        aria-labelledby="admin-quick-start-heading"
      >
        <h2 id="admin-quick-start-heading">Host quick-start</h2>
        <p>Three things to do before guests arrive:</p>
        <ol>
          <li>
            <strong>Share the guest menu</strong>
            <p>Copy the guest link or let guests scan the QR code.</p>
            <a href="#guest-menu-share">Guest link and QR</a>
          </li>
          <li>
            <strong>Create a shift code</strong>
            <p>Give staff a shift code so they can sign in to the queue and menu.</p>
            <Link to="/admin/shift-codes">Create a shift code</Link>
          </li>
          <li>
            <strong>Open the guest menu</strong>
            <p>Preview exactly what guests see on their phones.</p>
            <Link to={guestPath}>Open guest menu</Link>
          </li>
        </ol>
      </section>
      <section
        id="guest-menu-share"
        className="admin-guest-share"
        aria-label="Guest menu link"
      >
        <h2>Guest menu link</h2>
        <p className="admin-guest-url">
          <a href={guestUrl}>{guestUrl}</a>
        </p>
        <button type="button" className="admin-copy-button" onClick={() => void handleCopy()}>
          {copyStatus === 'copied' ? 'Copied' : copyStatus === 'failed' ? 'Copy failed' : 'Copy link'}
        </button>
        <div className="admin-qr-code" role="img" aria-label={`QR code for ${guestUrl}`}>
          <QRCodeSVG
            value={guestUrl}
            size={200}
            level="M"
            marginSize={4}
            aria-hidden="true"
            focusable="false"
          />
        </div>
      </section>
      <button
        type="button"
        className="admin-logout"
        disabled={loggingOut}
        onClick={() => void handleLogout()}
      >
        Log out
      </button>
    </main>
  )
}
