import { useEffect, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { usePageTitle } from '../usePageTitle'
import './LandingPage.css'

export const path = '/'

function normalizeSlug(value: string): string {
  const trimmed = value.trim()
  let candidate = trimmed
  if (/^[a-z][a-z0-9+.-]*:\/\//i.test(trimmed)) {
    try {
      candidate = new URL(trimmed).pathname
    } catch {
      return ''
    }
  } else {
    candidate = trimmed.split(/[?#]/, 1)[0]
  }
  return candidate
    .replace(/^\/+|\/+$/g, '')
    .replace(/^b\//i, '')
}

export default function LandingPage() {
  usePageTitle('Restaurant ordering')
  const navigate = useNavigate()
  const [error, setError] = useState(false)
  const [slug, setSlug] = useState('')

  useEffect(() => {
    fetch('/api/health')
      .then((res) => (res.ok ? res.json() : Promise.reject(new Error('bad status'))))
      .catch(() => setError(true))
  }, [])

  function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    const normalized = normalizeSlug(slug)
    if (!normalized) {
      return
    }
    navigate('/b/' + encodeURIComponent(normalized))
  }

  return (
    <main className="landing">
      <p className="kicker">Restaurant ordering</p>
      <h1>Opentap</h1>
      <p className="lede">
        Scan, order, enjoy. Guests order food and drinks from their phone; the team runs
        the queue and keeps the menu current.
      </p>
      <form className="guest-entry" onSubmit={handleSubmit}>
        <p className="guest-entry-copy">
          Have a link or QR code from your restaurant? Paste the restaurant link or enter
          its slug to open the menu.
        </p>
        <label htmlFor="bar-slug">Restaurant link or slug</label>
        <input
          id="bar-slug"
          type="text"
          placeholder="demo-bar or /b/demo-bar"
          autoComplete="off"
          autoCapitalize="none"
          autoCorrect="off"
          spellCheck={false}
          required
          value={slug}
          onChange={(event) => setSlug(event.target.value)}
        />
        <button type="submit" disabled={!slug.trim()}>
          Open menu
        </button>
      </form>
      {error && (
        <p className="status" role="status">
          We can't reach the restaurant service right now. Try again in a moment.
        </p>
      )}
      <nav className="host-links" aria-label="Get started">
        <Link to="/signup">Sign up</Link>
        <Link to="/login">Log in</Link>
        <Link to="/staff">Staff entry</Link>
      </nav>
    </main>
  )
}
