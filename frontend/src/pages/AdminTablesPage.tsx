import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { adminLoginPath } from '../adminLoginRedirect'
import { useModalDialog } from '../useModalDialog'
import { usePageTitle } from '../usePageTitle'
import './AdminTablesPage.css'

export const path = '/admin/tables'

type AdminTable = {
  id: string
  label: string
  number: string | null
  qr_token: string | null
  is_active: boolean
  created_at: string
  updated_at: string
}

type LoadStatus = 'loading' | 'error' | 'ready'
type Notice = { kind: 'status' | 'error'; message: string }

const TABLE_LABEL_MAX = 40
const TABLE_NUMBER_MAX = 20

function displayName(table: AdminTable): string {
  const label = (table.label ?? '').trim()
  if (label) return label
  const number = (table.number ?? '').trim()
  return number ? `Table ${number}` : `Table ${table.id.slice(0, 6)}`
}

function qrState(table: AdminTable): string {
  if (!table.is_active) return 'QR disabled'
  return table.qr_token ? 'QR active' : 'QR not generated'
}

function downloadName(table: AdminTable): string {
  const slug = displayName(table)
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, '-')
    .replace(/^-+|-+$/g, '')
  return `${slug || 'table'}-qr.png`
}

function qrUrl(table: AdminTable, kind: 'svg' | 'png'): string {
  const id = encodeURIComponent(table.id)
  const version = encodeURIComponent(table.qr_token ?? '')
  return `/api/admin/tables/${id}/qr.${kind}?v=${version}`
}

async function errorDetail(response: Response, fallback: string): Promise<string> {
  try {
    const body = (await response.json()) as { detail?: unknown }
    if (typeof body.detail === 'string') return body.detail
  } catch {
    // Keep the fallback when the error body is not JSON.
  }
  return fallback
}

export default function AdminTablesPage() {
  usePageTitle('Tables')
  const navigate = useNavigate()
  const location = useLocation()
  const [status, setStatus] = useState<LoadStatus>('loading')
  const [loadAttempt, setLoadAttempt] = useState(0)
  const [tables, setTables] = useState<AdminTable[]>([])
  const [label, setLabel] = useState('')
  const [number, setNumber] = useState('')
  const [editingId, setEditingId] = useState<string | null>(null)
  const [submitting, setSubmitting] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [notice, setNotice] = useState<Notice | null>(null)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [qrTable, setQrTable] = useState<AdminTable | null>(null)
  const [qrNotice, setQrNotice] = useState<Notice | null>(null)
  const labelInputRef = useRef<HTMLInputElement | null>(null)
  const qrTriggerRef = useRef<HTMLElement | null>(null)
  const qrOpenIdRef = useRef<string | null>(null)
  const closeQrDialog = () => {
    qrOpenIdRef.current = null
    setQrTable(null)
    setQrNotice(null)
  }
  const qrDialogRef = useModalDialog(qrTable !== null, closeQrDialog, qrTriggerRef)

  useEffect(() => {
    let active = true
    async function load() {
      try {
        const response = await fetch('/api/admin/tables')
        if (!active) return
        if (response.status === 401) {
          navigate(adminLoginPath(location.pathname), { replace: true })
          return
        }
        if (!response.ok) {
          setStatus('error')
          return
        }
        const body = (await response.json()) as { tables: AdminTable[] }
        if (active) {
          setTables(body.tables)
          setStatus('ready')
        }
      } catch {
        if (active) setStatus('error')
      }
    }
    void load()
    return () => {
      active = false
    }
  }, [navigate, location.pathname, loadAttempt])

  useEffect(() => {
    if (editingId !== null) labelInputRef.current?.focus()
  }, [editingId])

  const editingTable = tables.find((table) => table.id === editingId) ?? null

  function retryLoad() {
    setStatus('loading')
    setLoadAttempt((attempt) => attempt + 1)
  }

  function redirectIfUnauthorized(response: Response): boolean {
    if (response.status === 401) {
      navigate(adminLoginPath(location.pathname), { replace: true })
      return true
    }
    return false
  }

  function resetForm() {
    setEditingId(null)
    setLabel('')
    setNumber('')
    setFormError(null)
  }

  function startEdit(table: AdminTable) {
    setEditingId(table.id)
    setLabel(table.label ?? '')
    setNumber(table.number ?? '')
    setFormError(null)
    setNotice(null)
  }

  function validate(): string | null {
    const trimmedLabel = label.trim()
    const trimmedNumber = number.trim()
    if (!trimmedLabel) return 'Table label is required.'
    if (trimmedLabel.length > TABLE_LABEL_MAX) {
      return `Table label must be ${TABLE_LABEL_MAX} characters or fewer.`
    }
    if (trimmedNumber.length > TABLE_NUMBER_MAX) {
      return `Table number must be ${TABLE_NUMBER_MAX} characters or fewer.`
    }
    return null
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting) return
    setNotice(null)
    const validationError = validate()
    if (validationError !== null) {
      setFormError(validationError)
      return
    }
    setFormError(null)
    setSubmitting(true)
    const payload = { label: label.trim(), number: number.trim() }
    const isEditing = editingId !== null
    try {
      const response = await fetch(
        isEditing ? `/api/admin/tables/${encodeURIComponent(editingId)}` : '/api/admin/tables',
        {
          method: isEditing ? 'PATCH' : 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(payload),
        },
      )
      if (redirectIfUnauthorized(response)) return
      if (!response.ok) {
        setFormError(
          await errorDetail(
            response,
            isEditing ? 'Could not update table.' : 'Could not add table.',
          ),
        )
        return
      }
      const body = (await response.json()) as { table: AdminTable }
      if (isEditing) {
        setTables((current) =>
          current.map((table) => (table.id === body.table.id ? body.table : table)),
        )
        setQrTable((current) => (current?.id === body.table.id ? body.table : current))
        setNotice({ kind: 'status', message: 'Table updated.' })
      } else {
        setTables((current) => [...current, body.table])
        setNotice({ kind: 'status', message: 'Table added.' })
      }
      resetForm()
    } catch {
      setFormError(isEditing ? 'Could not update table.' : 'Could not add table.')
    } finally {
      setSubmitting(false)
    }
  }

  async function handleDeactivate(table: AdminTable) {
    const name = displayName(table)
    if (!window.confirm(`Deactivate ${name}? Its QR code will stop working.`)) return
    setNotice(null)
    setBusyId(table.id)
    try {
      const response = await fetch(
        `/api/admin/tables/${encodeURIComponent(table.id)}`,
        { method: 'DELETE' },
      )
      if (redirectIfUnauthorized(response)) return
      if (!response.ok) {
        setNotice({ kind: 'error', message: await errorDetail(response, 'Could not deactivate table.') })
        return
      }
      setTables((current) =>
        current.map((item) => (item.id === table.id ? { ...item, is_active: false } : item)),
      )
      setQrTable((current) => (current?.id === table.id ? null : current))
      if (editingId === table.id) resetForm()
      setNotice({ kind: 'status', message: 'Table deactivated.' })
    } catch {
      setNotice({ kind: 'error', message: 'Could not deactivate table.' })
    } finally {
      setBusyId(null)
    }
  }

  async function handleGenerateQr(table: AdminTable) {
    setNotice(null)
    setBusyId(table.id)
    try {
      const response = await fetch(
        `/api/admin/tables/${encodeURIComponent(table.id)}/qr/rotate`,
        { method: 'POST' },
      )
      if (redirectIfUnauthorized(response)) return
      if (!response.ok) {
        setNotice({
          kind: 'error',
          message: await errorDetail(response, 'Could not generate QR code.'),
        })
        return
      }
      const body = (await response.json()) as { table: AdminTable }
      setTables((current) =>
        current.map((item) => (item.id === body.table.id ? body.table : item)),
      )
      setNotice({ kind: 'status', message: 'QR code generated.' })
    } catch {
      setNotice({ kind: 'error', message: 'Could not generate QR code.' })
    } finally {
      setBusyId(null)
    }
  }

  async function handleRotateQr(table: AdminTable) {
    const name = displayName(table)
    if (
      !window.confirm(
        `Rotate the QR code for ${name}? Old printed codes will stop working immediately.`,
      )
    ) {
      return
    }
    setNotice(null)
    setQrNotice(null)
    setBusyId(table.id)
    const dialogStillOpen = () => qrOpenIdRef.current === table.id
    try {
      const response = await fetch(
        `/api/admin/tables/${encodeURIComponent(table.id)}/qr/rotate`,
        { method: 'POST' },
      )
      if (redirectIfUnauthorized(response)) return
      if (!response.ok) {
        const message = await errorDetail(response, 'Could not rotate QR code.')
        if (dialogStillOpen()) {
          setQrNotice({ kind: 'error', message })
        } else {
          setNotice({ kind: 'error', message })
        }
        return
      }
      const body = (await response.json()) as { table: AdminTable }
      setTables((current) =>
        current.map((item) => (item.id === body.table.id ? body.table : item)),
      )
      setQrTable((current) => (current?.id === body.table.id ? body.table : current))
      if (dialogStillOpen()) {
        setQrNotice({
          kind: 'status',
          message: 'QR code rotated. Old printed codes no longer work.',
        })
      }
    } catch {
      const message = 'Could not rotate QR code.'
      if (dialogStillOpen()) {
        setQrNotice({ kind: 'error', message })
      } else {
        setNotice({ kind: 'error', message })
      }
    } finally {
      setBusyId(null)
    }
  }

  return (
    <main className="admin-tables">
      <p className="back-link">
        <Link to="/admin">Back to admin</Link>
      </p>
      <h1>Tables</h1>

      {status === 'loading' && <p className="loading">Loading tables…</p>}

      {status === 'error' && (
        <div className="load-error">
          <p role="alert">Could not load tables</p>
          <button type="button" onClick={retryLoad}>
            Retry
          </button>
        </div>
      )}

      {status === 'ready' && (
        <>
          {notice !== null && (
            <p
              className={notice.kind === 'error' ? 'error' : 'notice'}
              role={notice.kind === 'error' ? 'alert' : 'status'}
              aria-live="polite"
            >
              {notice.message}
            </p>
          )}

          <form className="table-form" onSubmit={handleSubmit} noValidate>
            <h2>{editingTable ? `Edit ${displayName(editingTable)}` : 'Add a table'}</h2>
            <div className="field">
              <label htmlFor="table-label">Table label</label>
              <input
                id="table-label"
                ref={labelInputRef}
                type="text"
                maxLength={TABLE_LABEL_MAX}
                value={label}
                aria-describedby="table-label-hint"
                onChange={(event) => {
                  setLabel(event.target.value)
                  setFormError(null)
                }}
              />
              <p id="table-label-hint" className="field-hint">
                Shown on QR print cards and in the queue, for example “Table 12” or “Patio 3”.
              </p>
            </div>
            <div className="field">
              <label htmlFor="table-number">Table number (optional)</label>
              <input
                id="table-number"
                type="text"
                maxLength={TABLE_NUMBER_MAX}
                value={number}
                onChange={(event) => {
                  setNumber(event.target.value)
                  setFormError(null)
                }}
              />
            </div>
            {formError !== null && (
              <p className="error" role="alert">
                {formError}
              </p>
            )}
            <div className="form-actions">
              <button type="submit" disabled={submitting}>
                {editingTable ? 'Save changes' : 'Add table'}
              </button>
              {editingTable && (
                <button type="button" className="secondary" onClick={resetForm}>
                  Cancel
                </button>
              )}
            </div>
          </form>

          <section className="table-list" aria-label="Tables list">
            {tables.length === 0 ? (
              <p className="empty">No tables yet. Add your first table to generate a QR code.</p>
            ) : (
              <ul>
                {tables.map((table) => {
                  const name = displayName(table)
                  const state = qrState(table)
                  const stateClass = table.is_active ? 'active' : 'inactive'
                  return (
                    <li key={table.id} className="table-row">
                      <div className="row-head">
                        <strong>{name}</strong>
                        <div className="badges">
                          <span className={`state state-${stateClass}`}>
                            {table.is_active ? 'Active' : 'Inactive'}
                          </span>
                          <span className={`state state-qr-${stateClass}`}>{state}</span>
                        </div>
                      </div>
                      {table.number && (
                        <p className="row-meta">Table number: {table.number}</p>
                      )}
                      {table.is_active && table.qr_token ? (
                        <p className="row-meta">
                          Guest link: <code>/t/{table.qr_token}</code>
                        </p>
                      ) : (
                        <p className="row-meta">
                          {table.is_active
                            ? 'No QR code yet.'
                            : 'QR code disabled. Old printed codes no longer work.'}
                        </p>
                      )}
                      <div className="row-actions">
                        {table.is_active && table.qr_token && (
                          <button
                            type="button"
                            aria-label={`Show QR code for ${name}`}
                            onClick={(event) => {
                              qrTriggerRef.current = event.currentTarget
                              qrOpenIdRef.current = table.id
                              setQrTable(table)
                              setQrNotice(null)
                              setNotice(null)
                            }}
                          >
                            Show QR
                          </button>
                        )}
                        {table.is_active && !table.qr_token && (
                          <button
                            type="button"
                            aria-label={`Generate QR code for ${name}`}
                            disabled={busyId === table.id}
                            onClick={() => void handleGenerateQr(table)}
                          >
                            Generate QR
                          </button>
                        )}
                        {table.is_active && (
                          <button
                            type="button"
                            className="danger"
                            aria-label={`Deactivate ${name}`}
                            disabled={busyId === table.id}
                            onClick={() => void handleDeactivate(table)}
                          >
                            Deactivate
                          </button>
                        )}
                        <button
                          type="button"
                          className="secondary"
                          aria-label={`Edit ${name}`}
                          onClick={() => startEdit(table)}
                        >
                          Edit
                        </button>
                      </div>
                    </li>
                  )
                })}
              </ul>
            )}
          </section>
        </>
      )}

      {qrTable !== null && (
        <div className="qr-dialog-backdrop">
          <div
            ref={qrDialogRef}
            className="qr-dialog"
            role="dialog"
            aria-modal="true"
            aria-labelledby="qr-dialog-title"
            tabIndex={-1}
          >
            <div className="dialog-head">
              <h2 id="qr-dialog-title">QR code for {displayName(qrTable)}</h2>
              <button type="button" onClick={closeQrDialog}>
                Close
              </button>
            </div>
            <div className="qr-print-sheet">
              <div className="qr-preview" role="img" aria-label={`QR code for ${displayName(qrTable)}`}>
                <img src={qrUrl(qrTable, 'svg')} alt="" />
              </div>
              <p className="qr-print-label">{displayName(qrTable)}</p>
              <p className="qr-print-hint">Scan to view the menu and order</p>
            </div>
            <p className="qr-url">
              <code>/t/{qrTable.qr_token}</code>
            </p>
            <p className="qr-warning">
              Rotating this QR code replaces it everywhere. Old printed codes stop working
              immediately.
            </p>
            {qrNotice !== null && (
              <p
                className={qrNotice.kind === 'error' ? 'error' : 'notice'}
                role={qrNotice.kind === 'error' ? 'alert' : 'status'}
                aria-live="polite"
              >
                {qrNotice.message}
              </p>
            )}
            <div className="qr-actions">
              <a href={qrUrl(qrTable, 'png')} download={downloadName(qrTable)}>
                Download PNG
              </a>
              <button type="button" onClick={() => window.print()}>
                Print QR
              </button>
              <button
                type="button"
                className="danger"
                disabled={busyId === qrTable.id}
                onClick={() => void handleRotateQr(qrTable)}
              >
                Rotate QR code
              </button>
            </div>
          </div>
        </div>
      )}
    </main>
  )
}
