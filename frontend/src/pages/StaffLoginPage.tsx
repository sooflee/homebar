import { useState } from 'react'
import type { FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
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
      setError(
        response.status === 401
          ? 'Invalid or expired code'
          : 'Could not reach the server. Try again.',
      )
    } catch {
      setError('Could not reach the server. Try again.')
    }
    setSubmitting(false)
  }

  return (
    <main className="staff-login">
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
