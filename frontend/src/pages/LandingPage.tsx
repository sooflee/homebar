import { useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import GuestEntryForm from '../GuestEntryForm'
import { usePageTitle } from '../usePageTitle'
import './LandingPage.css'

export const path = '/'

export default function LandingPage() {
  usePageTitle('Restaurant ordering')
  const [error, setError] = useState(false)

  useEffect(() => {
    fetch('/api/health')
      .then((res) => (res.ok ? res.json() : Promise.reject(new Error('bad status'))))
      .catch(() => setError(true))
  }, [])

  return (
    <main className="landing">
      <p className="kicker">Restaurant ordering</p>
      <h1>Opentap</h1>
      <p className="lede">
        Scan, order, enjoy. Guests order food and drinks from their phone; the team runs
        the queue and keeps the menu current.
      </p>
      <GuestEntryForm copy="Have a link or QR code from your restaurant? Paste the restaurant or table link, or enter its slug to open the menu." />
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
