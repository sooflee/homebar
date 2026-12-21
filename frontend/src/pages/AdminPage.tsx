import { useEffect, useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import '../HostAuth.css'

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
  const [state, setState] = useState<State>({ status: 'loading' })
  const [loggingOut, setLoggingOut] = useState(false)

  useEffect(() => {
    let active = true

    async function load() {
      try {
        const response = await fetch('/api/auth/me')
        if (!active) return
        if (response.status === 401) {
          navigate('/login', { replace: true })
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
  }, [navigate])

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
        <p className="host-auth-hint">Loading…</p>
      </main>
    )
  }

  if (state.status === 'error') {
    return (
      <main className="host-auth">
        <h1>Could not load your bar</h1>
        <p className="host-auth-hint">We couldn&apos;t check your session. Please try again.</p>
        <p>
          <Link to="/login">Back to log in</Link>
        </p>
      </main>
    )
  }

  const { user, bar } = state.me
  const guestPath = `/b/${encodeURIComponent(bar.slug)}`

  return (
    <main className="host-auth admin-home">
      <p className="kicker">Host admin</p>
      <h1>{bar.name}</h1>
      <p className="admin-signed-in">Signed in as {user.email}</p>
      <p className="host-auth-hint">
        Guests open your menu at <code>{guestPath}</code>.
      </p>
      <p>
        <Link to={guestPath}>View guest menu</Link>
      </p>
      <nav aria-label="Admin sections" className="admin-sections">
        <Link to="/admin/settings">Bar settings</Link>
        <Link to="/admin/orders">Order history</Link>
        <Link to="/admin/shift-codes">Shift codes</Link>
      </nav>
      <section className="admin-coming-soon">
        <h2>Coming soon</h2>
        <p>Menu management and QR/share are coming soon.</p>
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
