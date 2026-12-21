import { useEffect, useState } from 'react'
import './App.css'
import GuestMenu from './GuestMenu'

type Health = { status: string; database: boolean }

function guestSlug(pathname: string): string | null {
  const match = /^\/b\/([^/]+)\/?$/.exec(pathname)
  if (!match) {
    return null
  }
  try {
    return decodeURIComponent(match[1])
  } catch {
    return null
  }
}

function App() {
  const slug = guestSlug(window.location.pathname)
  const [health, setHealth] = useState<Health | null>(null)
  const [error, setError] = useState(false)

  useEffect(() => {
    if (slug !== null) {
      return
    }
    fetch('/api/health')
      .then((res) => (res.ok ? res.json() : Promise.reject(new Error('bad status'))))
      .then((data: Health) => setHealth(data))
      .catch(() => setError(true))
  }, [slug])

  if (slug !== null) {
    return <GuestMenu slug={slug} />
  }

  const state = health ? 'ok' : error ? 'down' : 'loading'
  const message = health
    ? 'API and database are reachable.'
    : error
      ? 'API is not reachable yet.'
      : 'Checking API…'

  return (
    <main className="shell">
      <p className="kicker">Home bar ordering</p>
      <h1>Homebar</h1>
      <p className="lede">
        Scan, order, sip. Guests order drinks from their phone; the bartender runs the
        queue and keeps the menu current.
      </p>
      <p className="status" data-state={state}>
        {message}
      </p>
    </main>
  )
}

export default App
