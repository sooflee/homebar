import { useEffect, useState } from 'react'
import './LandingPage.css'

export const path = '/'

type Health = { status: string; database: boolean }

export default function LandingPage() {
  const [health, setHealth] = useState<Health | null>(null)
  const [error, setError] = useState(false)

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

  return (
    <main className="landing">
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
