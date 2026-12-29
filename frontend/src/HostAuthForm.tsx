import { useState, type FormEvent } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { ADMIN_HOME, safeAdminNext } from './adminLoginRedirect'
import './HostAuth.css'

type Mode = 'signup' | 'login'

export default function HostAuthForm({ mode }: { mode: Mode }) {
  const navigate = useNavigate()
  const [searchParams] = useSearchParams()
  const isSignup = mode === 'signup'
  const requestedNext = isSignup ? null : safeAdminNext(searchParams.get('next'))
  const showContinueHint = requestedNext !== null && requestedNext !== ADMIN_HOME
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [barName, setBarName] = useState('')
  const [slug, setSlug] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting) return
    setSubmitting(true)
    setError(null)
    try {
      const response = await fetch(isSignup ? '/api/auth/signup' : '/api/auth/login', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(
          isSignup
            ? { email, password, bar_name: barName, slug: slug.trim() }
            : { email, password },
        ),
      })
      if (response.ok) {
        navigate(isSignup ? ADMIN_HOME : (requestedNext ?? ADMIN_HOME), { replace: true })
        return
      }
      let message = 'Something went wrong. Please try again.'
      try {
        const body = (await response.json()) as { detail?: unknown }
        if (typeof body.detail === 'string') {
          message = body.detail
        }
      } catch {
        // Ignore non-JSON error bodies and keep the fallback message.
      }
      setError(message)
    } catch {
      setError('Could not reach the server. Please try again.')
    }
    setSubmitting(false)
  }

  return (
    <main className="host-auth">
      <p className="back-link">
        <Link to="/">Back to Opentap</Link>
      </p>
      <p className="kicker">{isSignup ? 'Host signup' : 'Host login'}</p>
      <h1>{isSignup ? 'Create your restaurant' : 'Log in'}</h1>
      {showContinueHint && <p className="host-auth-hint">Log in to continue</p>}
      <form className="host-auth-form" onSubmit={handleSubmit} noValidate>
        <label htmlFor="auth-email">Email</label>
        <input
          id="auth-email"
          name="email"
          type="email"
          autoComplete="email"
          required
          value={email}
          onChange={(event) => setEmail(event.target.value)}
        />
        <label htmlFor="auth-password">Password</label>
        <input
          id="auth-password"
          name="password"
          type="password"
          autoComplete={isSignup ? 'new-password' : 'current-password'}
          required
          value={password}
          onChange={(event) => setPassword(event.target.value)}
        />
        {isSignup && (
          <>
            <label htmlFor="auth-bar-name">Restaurant name</label>
            <input
              id="auth-bar-name"
              name="bar_name"
              type="text"
              autoComplete="organization"
              required
              maxLength={80}
              value={barName}
              onChange={(event) => setBarName(event.target.value)}
            />
            <label htmlFor="auth-slug">Slug</label>
            <input
              id="auth-slug"
              name="slug"
              type="text"
              autoCapitalize="none"
              spellCheck={false}
              required
              maxLength={40}
              value={slug}
              onChange={(event) => setSlug(event.target.value)}
            />
            <p className="host-auth-hint">Guests will open your menu at /b/&lt;slug&gt;.</p>
          </>
        )}
        {error && (
          <p className="auth-error" role="alert">
            {error}
          </p>
        )}
        <button type="submit" disabled={submitting}>
          {submitting ? 'Please wait…' : isSignup ? 'Create restaurant' : 'Log in'}
        </button>
      </form>
      <p className="host-auth-switch">
        {isSignup ? (
          <>
            Already hosting? <Link to="/login">Log in</Link>
          </>
        ) : (
          <>
            New host? <Link to="/signup">Sign up</Link>
          </>
        )}
      </p>
    </main>
  )
}
