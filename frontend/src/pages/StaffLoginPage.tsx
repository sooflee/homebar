import { useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { usePageTitle } from '../usePageTitle'
import './StaffLoginPage.css'

export const path = '/staff'

export default function StaffLoginPage() {
  usePageTitle('Staff sign in')
  const navigate = useNavigate()
  const [code, setCode] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting) return
    setSubmitting(true)
    setError(null)
    try {
      const response = await fetch('/api/staff/session', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ code }),
      })
      if (response.ok) {
        setSubmitting(false)
        navigate('/staff/queue')
        return
      }
      if (response.status === 401) {
        setError('Invalid or expired code')
      } else {
        let message = 'Could not sign in. Try again.'
        try {
          const body = (await response.json()) as { detail?: unknown }
          if (typeof body.detail === 'string' && body.detail.trim() !== '') {
            message = body.detail
          }
        } catch {
          // Ignore non-JSON error bodies and keep the fallback message.
        }
        setError(message)
      }
    } catch {
      setError('Could not reach the server. Try again.')
    }
    setSubmitting(false)
  }

  return (
    <main className="staff-login">
      <nav className="staff-login-links" aria-label="Staff sign-in links">
        <Link to="/">Back to Homebar</Link>
        <Link to="/login">Host log in</Link>
      </nav>
      <p className="kicker">Staff</p>
      <h1>Staff sign in</h1>
      <p className="helper">Enter the shift code from your host to start a shift.</p>
      <form className="staff-login-form" onSubmit={handleSubmit}>
        <label htmlFor="shift-code">Shift code</label>
        <input
          id="shift-code"
          name="code"
          type="text"
          value={code}
          onChange={(event) => setCode(event.target.value)}
          autoCapitalize="characters"
          autoComplete="off"
          spellCheck={false}
          placeholder="XXXX-XXXX-XXXX"
        />
        {error && (
          <p className="error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" disabled={submitting}>
          Start shift
        </button>
      </form>
    </main>
  )
}
