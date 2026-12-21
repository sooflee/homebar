import { useEffect, useState, type FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import './LandingPage.css'

export const path = '/'

type Health = { status: string; database: boolean }

function normalizeSlug(value: string): string {
  return value
    .trim()
    .replace(/^\/+|\/+$/g, '')
    .replace(/^b\//, '')
}

export default function LandingPage() {
  const navigate = useNavigate()
  const [health, setHealth] = useState<Health | null>(null)
  const [error, setError] = useState(false)
  const [slug, setSlug] = useState('')

  useEffect(() => {
    fetch('/api/health')
      .then((res) => (res.ok ? res.json() : Promise.reject(new Error('bad status'))))
      .then((data: Health) => setHealth(data))
      .catch(() => setError(true))
  }, [])

  const state = health ? 'ok' : error ? 'down' : 'loading'
  const message = health
    ? 'API and database are reachable.'
    : error
      ? 'API is not reachable yet.'
      : 'Checking API…'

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
      <p className="kicker">Home bar ordering</p>
      <h1>Homebar</h1>
      <p className="lede">
        Scan, order, sip. Guests order drinks from their phone; the bartender runs the
        queue and keeps the menu current.
      </p>
      <form className="guest-entry" onSubmit={handleSubmit}>
        <p className="guest-entry-copy">
          Have a link or QR code from your host? Enter the bar code from it to open the
          menu.
        </p>
        <label htmlFor="bar-slug">Bar code</label>
        <input
          id="bar-slug"
          type="text"
          placeholder="demo-bar"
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
      <p className="status" data-state={state}>
        {message}
      </p>
      <nav className="host-links" aria-label="Get started">
        <Link to="/signup">Sign up</Link>
        <Link to="/login">Log in</Link>
        <Link to="/staff">Staff entry</Link>
      </nav>
    </main>
  )
}
