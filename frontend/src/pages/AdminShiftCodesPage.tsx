import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { adminLoginPath } from '../adminLoginRedirect'
import { usePageTitle } from '../usePageTitle'
import './AdminShiftCodesPage.css'

export const path = '/admin/shift-codes'

type StaffRole = 'bartender' | 'server'

type ShiftCode = {
  id: string
  label: string
  role: StaffRole | string
  created_at: string
  expires_at: string | null
  revoked_at: string | null
}

type LoadStatus = 'loading' | 'error' | 'ready'

function codeState(code: ShiftCode): 'Revoked' | 'Expired' | 'Active' {
  if (code.revoked_at !== null) {
    return 'Revoked'
  }
  if (code.expires_at !== null && Date.parse(code.expires_at) <= Date.now()) {
    return 'Expired'
  }
  return 'Active'
}

function formatTime(iso: string): string {
  return new Date(iso).toLocaleString()
}

function roleLabel(role: string): string {
  if (role === 'bartender') return 'Bartender'
  if (role === 'server') return 'Server'
  return role
}

const LOCAL_DATETIME_RE = /^(\d{4})-(\d{2})-(\d{2})[ T](\d{2}):(\d{2})$/

function parseLocalDateTime(value: string): string | null {
  const match = LOCAL_DATETIME_RE.exec(value)
  if (match === null) {
    return null
  }
  const year = Number(match[1])
  const month = Number(match[2])
  const day = Number(match[3])
  const hour = Number(match[4])
  const minute = Number(match[5])
  const date = new Date(year, month - 1, day, hour, minute, 0)
  if (
    date.getFullYear() !== year ||
    date.getMonth() !== month - 1 ||
    date.getDate() !== day ||
    date.getHours() !== hour ||
    date.getMinutes() !== minute
  ) {
    return null
  }
  return date.toISOString().slice(0, 19) + 'Z'
}

async function fetchShiftCodes(): Promise<ShiftCode[] | null> {
  const response = await fetch('/api/admin/shift-codes')
  if (response.status === 401) {
    return null
  }
  if (!response.ok) {
    throw new Error('Could not load shift codes')
  }
  const data = (await response.json()) as { shift_codes: ShiftCode[] }
  return data.shift_codes
}

export default function AdminShiftCodesPage() {
  usePageTitle('Shift codes')
  const navigate = useNavigate()
  const location = useLocation()
  const [status, setStatus] = useState<LoadStatus>('loading')
  const [codes, setCodes] = useState<ShiftCode[]>([])
  const [label, setLabel] = useState('')
  const [role, setRole] = useState<StaffRole>('bartender')
  const [expiresAt, setExpiresAt] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [created, setCreated] = useState<{ code: string; shiftCode: ShiftCode } | null>(null)
  const [copyStatus, setCopyStatus] = useState<'idle' | 'copied' | 'failed'>('idle')
  const [revokingId, setRevokingId] = useState<string | null>(null)
  const [revokeError, setRevokeError] = useState(false)
  const newCodeHeadingRef = useRef<HTMLHeadingElement>(null)

  useEffect(() => {
    if (created !== null) {
      newCodeHeadingRef.current?.focus()
    }
  }, [created])

  useEffect(() => {
    let active = true
    fetchShiftCodes()
      .then((list) => {
        if (!active) return
        if (list === null) {
          navigate(adminLoginPath(location.pathname), { replace: true })
          return
        }
        setCodes(list)
        setStatus('ready')
      })
      .catch(() => {
        if (active) setStatus('error')
      })
    return () => {
      active = false
    }
  }, [navigate, location.pathname])

  function retryLoad() {
    setStatus('loading')
    fetchShiftCodes()
      .then((list) => {
        if (list === null) {
          navigate(adminLoginPath(location.pathname), { replace: true })
          return
        }
        setCodes(list)
        setStatus('ready')
      })
      .catch(() => setStatus('error'))
  }

  async function handleCreate(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting) return
    setFormError(null)
    const payload: Record<string, string> = { label, role }
    const trimmedExpiry = expiresAt.trim()
    if (trimmedExpiry !== '') {
      const utcExpiry = parseLocalDateTime(trimmedExpiry)
      if (utcExpiry === null) {
        setFormError('Expires at must use YYYY-MM-DD HH:MM format.')
        return
      }
      payload.expires_at = utcExpiry
    }
    setSubmitting(true)
    try {
      const response = await fetch('/api/admin/shift-codes', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      })
      if (response.status === 401) {
        navigate(adminLoginPath(location.pathname), { replace: true })
        return
      }
      if (!response.ok) {
        let message = 'Could not create shift code.'
        try {
          const body = (await response.json()) as { detail?: unknown }
          if (typeof body.detail === 'string') {
            message = body.detail
          }
        } catch {
          // Keep the generic message when the error body is not JSON.
        }
        setFormError(message)
        return
      }
      const body = (await response.json()) as { shift_code: ShiftCode; code: string }
      setCreated({ code: body.code, shiftCode: body.shift_code })
      setCopyStatus('idle')
      setCodes((current) => [body.shift_code, ...current])
      setLabel('')
      setExpiresAt('')
      setFormError(null)
    } catch {
      setFormError('Could not create shift code.')
    } finally {
      setSubmitting(false)
    }
  }

  async function handleCopy() {
    if (created === null) return
    try {
      await navigator.clipboard.writeText(created.code)
      setCopyStatus('copied')
    } catch {
      setCopyStatus('failed')
    }
  }

  async function handleRevoke(id: string) {
    if (!window.confirm('Revoke this shift code?')) return
    setRevokeError(false)
    setRevokingId(id)
    try {
      const response = await fetch(`/api/admin/shift-codes/${encodeURIComponent(id)}`, {
        method: 'DELETE',
      })
      if (response.status === 401) {
        navigate(adminLoginPath(location.pathname), { replace: true })
        return
      }
      if (!response.ok) {
        setRevokeError(true)
        return
      }
      try {
        const refreshed = await fetch('/api/admin/shift-codes')
        if (refreshed.status === 401) {
          navigate(adminLoginPath(location.pathname), { replace: true })
          return
        }
        if (!refreshed.ok) {
          setRevokeError(true)
          return
        }
        const data = (await refreshed.json()) as { shift_codes: ShiftCode[] }
        setCodes(data.shift_codes)
      } catch {
        setRevokeError(true)
      }
    } catch {
      setRevokeError(true)
    } finally {
      setRevokingId(null)
    }
  }

  return (
    <main className="admin-shift-codes">
      <p className="back-link">
        <Link to="/admin">Back to admin</Link>
      </p>
      <h1>Shift codes</h1>

      {status === 'loading' && <p className="loading">Loading shift codes…</p>}

      {status === 'error' && (
        <div className="load-error">
          <p role="alert">Could not load shift codes</p>
          <button type="button" onClick={retryLoad}>
            Retry
          </button>
        </div>
      )}

      {status === 'ready' && (
        <>
          {created !== null && (
            <section
              aria-labelledby="new-shift-code-heading"
              className="new-shift-code"
            >
              <h2 id="new-shift-code-heading" tabIndex={-1} ref={newCodeHeadingRef}>
                New shift code
              </h2>
              <div role="status" aria-live="polite" aria-atomic="true">
                <code>{created.code}</code>
                <p className="created-meta">
                  {created.shiftCode.label || 'Unlabeled'} ·{' '}
                  {roleLabel(created.shiftCode.role)} · Expires{' '}
                  {created.shiftCode.expires_at === null ? (
                    'Never'
                  ) : (
                    <time dateTime={created.shiftCode.expires_at}>
                      {formatTime(created.shiftCode.expires_at)}
                    </time>
                  )}
                </p>
                <p className="helper">This code will not be shown again.</p>
              </div>
              <button type="button" onClick={() => void handleCopy()}>
                {copyStatus === 'copied'
                  ? 'Copied'
                  : copyStatus === 'failed'
                    ? 'Copy failed'
                    : 'Copy code'}
              </button>
              {copyStatus !== 'idle' && (
                <p role="status" aria-live="polite">
                  {copyStatus === 'copied'
                    ? 'Code copied to clipboard.'
                    : 'Could not copy code. Copy it manually.'}
                </p>
              )}
            </section>
          )}

          <form className="shift-code-form" onSubmit={handleCreate}>
            <h2>Create a shift code</h2>
            <div className="field">
              <label htmlFor="shift-code-label">Label</label>
              <input
                id="shift-code-label"
                type="text"
                maxLength={80}
                value={label}
                onChange={(event) => setLabel(event.target.value)}
              />
            </div>
            <div className="field">
              <label htmlFor="shift-code-role">Role</label>
              <select
                id="shift-code-role"
                value={role}
                onChange={(event) => setRole(event.target.value as StaffRole)}
              >
                <option value="bartender">Bartender</option>
                <option value="server">Server</option>
              </select>
            </div>
            <div className="field">
              <label htmlFor="shift-code-expires">Expires at (optional)</label>
              <input
                id="shift-code-expires"
                type="text"
                placeholder="YYYY-MM-DD HH:MM"
                autoComplete="off"
                aria-describedby="shift-code-expires-hint"
                value={expiresAt}
                onChange={(event) => setExpiresAt(event.target.value)}
              />
              <p id="shift-code-expires-hint" className="helper">
                Leave blank for no expiry. Use YYYY-MM-DD HH:MM in your local time.
              </p>
            </div>
            {formError !== null && (
              <p className="error" role="alert">
                {formError}
              </p>
            )}
            <button type="submit" disabled={submitting}>
              Create code
            </button>
          </form>

          <section className="shift-code-list" aria-label="Shift codes list">
            {revokeError && (
              <p className="error" role="alert">
                Could not revoke shift code.
              </p>
            )}
            {codes.length === 0 ? (
              <p className="empty">No shift codes yet.</p>
            ) : (
              <ul>
                {codes.map((code) => {
                  const state = codeState(code)
                  return (
                    <li key={code.id} className="shift-code-row">
                      <div className="row-head">
                        <strong>{code.label || 'Unlabeled'}</strong>
                        <span className={`state state-${state.toLowerCase()}`}>{state}</span>
                      </div>
                      <dl className="row-meta">
                        <div>
                          <dt>Role</dt>
                          <dd>{code.role}</dd>
                        </div>
                        <div>
                          <dt>Created</dt>
                          <dd>
                            <time dateTime={code.created_at}>{formatTime(code.created_at)}</time>
                          </dd>
                        </div>
                        <div>
                          <dt>Expires</dt>
                          <dd>
                            {code.expires_at === null ? (
                              'Never'
                            ) : (
                              <time dateTime={code.expires_at}>
                                {formatTime(code.expires_at)}
                              </time>
                            )}
                          </dd>
                        </div>
                        {code.revoked_at !== null && (
                          <div>
                            <dt>Revoked</dt>
                            <dd>
                              <time dateTime={code.revoked_at}>
                                {formatTime(code.revoked_at)}
                              </time>
                            </dd>
                          </div>
                        )}
                      </dl>
                      {code.revoked_at === null && (
                        <button
                          type="button"
                          aria-label={`Revoke shift code ${code.label || 'Unlabeled'} created ${formatTime(code.created_at)}`}
                          className="revoke-button"
                          disabled={revokingId === code.id}
                          onClick={() => void handleRevoke(code.id)}
                        >
                          Revoke
                        </button>
                      )}
                    </li>
                  )
                })}
              </ul>
            )}
          </section>
        </>
      )}
    </main>
  )
}
