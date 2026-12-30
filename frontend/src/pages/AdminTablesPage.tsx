import { useEffect, useRef, useState } from 'react'
import type { FormEvent } from 'react'
import { flushSync } from 'react-dom'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { adminLoginPath } from '../adminLoginRedirect'
import { usePageTitle } from '../usePageTitle'
import './AdminTableQrPage.css'

export const path = '/admin/tables'

type Table = {
  id: string
  label: string
  qr_token: string
  is_active: boolean
  created_at: string
  updated_at: string
}

type QrData = {
  table: { id: string; label: string; is_active: boolean }
  url: string
  svg: string
}

type TablesState =
  | { status: 'loading' }
  | { status: 'error' }
  | { status: 'ready'; tables: Table[] }

type QrState =
  | { status: 'ready'; tableId: string; data: QrData }
  | { status: 'error'; tableId: string }
  | { status: 'inactive'; tableId: string }

type PrintAllState =
  | { status: 'idle' }
  | { status: 'loading' }
  | { status: 'empty' }
  | { status: 'error'; message: string }
  | { status: 'ready'; cards: QrData[]; skipped: string[] }

type Notice = { kind: 'status' | 'error'; message: string }
type QrNotice = Notice & { tableId: string }

const TABLE_LABEL_MAX = 80
const BULK_MAX_COUNT = 50

function displayName(table: Table): string {
  return `Table ${table.label.trim()}`
}

function qrRef(table: Table): string {
  return `table ${table.label.trim()}`
}

function sortTables(tables: Table[]): Table[] {
  return [...tables].sort(
    (a, b) =>
      a.label.localeCompare(b.label, undefined, { sensitivity: 'base' }) ||
      a.id.localeCompare(b.id),
  )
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
  const navigate = useNavigate()
  const location = useLocation()
  const isQrRoute = location.pathname === '/admin/tables/qr'
  usePageTitle(isQrRoute ? 'Table QR codes' : 'Tables')
  const [tablesState, setTablesState] = useState<TablesState>({ status: 'loading' })
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [loadAttempt, setLoadAttempt] = useState(0)
  const [qrState, setQrState] = useState<QrState | null>(null)
  const [qrAttempt, setQrAttempt] = useState(0)
  const [editingId, setEditingId] = useState<string | null>(null)
  const [label, setLabel] = useState('')
  const [submitting, setSubmitting] = useState(false)
  const [formError, setFormError] = useState<string | null>(null)
  const [actionNotice, setActionNotice] = useState<Notice | null>(null)
  const [qrNotice, setQrNotice] = useState<QrNotice | null>(null)
  const [busyId, setBusyId] = useState<string | null>(null)
  const [bulkStart, setBulkStart] = useState('1')
  const [bulkCount, setBulkCount] = useState('1')
  const [bulkSubmitting, setBulkSubmitting] = useState(false)
  const [bulkError, setBulkError] = useState<string | null>(null)
  const [printAllState, setPrintAllState] = useState<PrintAllState>({ status: 'idle' })
  const printAllPendingRef = useRef(false)
  const printAllRequestRef = useRef(0)
  const labelInputRef = useRef<HTMLInputElement | null>(null)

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
          setTablesState({ status: 'error' })
          return
        }
        const data = (await response.json()) as { tables: Table[] }
        if (!active) return
        setTablesState({ status: 'ready', tables: data.tables })
        setSelectedId((current) => {
          if (current && data.tables.some((table) => table.id === current)) {
            return current
          }
          const firstActive = data.tables.find((table) => table.is_active)
          return firstActive?.id ?? data.tables[0]?.id ?? null
        })
      } catch {
        if (active) {
          setTablesState({ status: 'error' })
        }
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

  useEffect(() => {
    if (printAllState.status === 'ready' && printAllPendingRef.current) {
      printAllPendingRef.current = false
      window.print()
    }
  }, [printAllState])

  const selectedTable =
    tablesState.status === 'ready'
      ? (tablesState.tables.find((table) => table.id === selectedId) ?? null)
      : null
  const selectedTableId = selectedTable?.id ?? null
  const selectedTableActive = selectedTable?.is_active ?? false
  const editingTable =
    tablesState.status === 'ready' && editingId !== null
      ? (tablesState.tables.find((table) => table.id === editingId) ?? null)
      : null

  useEffect(() => {
    if (selectedTableId === null || !selectedTableActive) {
      return
    }
    let active = true
    const tableId = selectedTableId
    async function loadQr() {
      try {
        const response = await fetch(
          `/api/admin/tables/${encodeURIComponent(tableId)}/qr`,
        )
        if (!active) return
        if (response.status === 401) {
          navigate(adminLoginPath(location.pathname), { replace: true })
          return
        }
        if (response.status === 409) {
          setQrState({ status: 'inactive', tableId })
          return
        }
        if (!response.ok) {
          setQrState({ status: 'error', tableId })
          return
        }
        const data = (await response.json()) as QrData
        if (active) {
          setQrState({ status: 'ready', tableId, data })
        }
      } catch {
        if (active) {
          setQrState({ status: 'error', tableId })
        }
      }
    }
    void loadQr()
    return () => {
      active = false
    }
  }, [
    selectedTableId,
    selectedTableActive,
    navigate,
    location.pathname,
    qrAttempt,
  ])

  const qrForTable =
    selectedTable !== null && qrState !== null && qrState.tableId === selectedTable.id
      ? qrState
      : null
  const qrStatus =
    selectedTable === null
      ? 'idle'
      : !selectedTable.is_active || qrForTable?.status === 'inactive'
        ? 'inactive'
        : qrForTable === null
          ? 'loading'
          : qrForTable.status
  const qrData = qrForTable?.status === 'ready' ? qrForTable.data : null
  const selectedQrNotice =
    qrNotice !== null && selectedTable !== null && qrNotice.tableId === selectedTable.id
      ? qrNotice
      : null

  function redirectIfUnauthorized(response: Response): boolean {
    if (response.status === 401) {
      navigate(adminLoginPath(location.pathname), { replace: true })
      return true
    }
    return false
  }

  function selectTable(tableId: string) {
    setQrState(null)
    setQrNotice(null)
    setSelectedId(tableId)
  }

  function retryTables() {
    setQrState(null)
    setTablesState({ status: 'loading' })
    setLoadAttempt((attempt) => attempt + 1)
  }

  function retryQr() {
    setQrState(null)
    setQrAttempt((attempt) => attempt + 1)
  }

  function resetForm() {
    setEditingId(null)
    setLabel('')
    setFormError(null)
  }

  function startEdit(table: Table) {
    setEditingId(table.id)
    setLabel(table.label)
    setFormError(null)
    setActionNotice(null)
  }

  function validateLabel(value: string): string | null {
    const trimmed = value.trim()
    if (trimmed === '') return 'Table label is required.'
    if (trimmed.length > TABLE_LABEL_MAX) {
      return `Table label must be 1-${TABLE_LABEL_MAX} characters.`
    }
    return null
  }

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (submitting) return
    setActionNotice(null)
    const validationError = validateLabel(label)
    if (validationError !== null) {
      setFormError(validationError)
      return
    }
    setFormError(null)
    setSubmitting(true)
    const isEditing = editingId !== null
    const trimmed = label.trim()
    try {
      const response = await fetch(
        isEditing
          ? `/api/admin/tables/${encodeURIComponent(editingId)}`
          : '/api/admin/tables',
        {
          method: isEditing ? 'PATCH' : 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ label: trimmed }),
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
      const body = (await response.json()) as { table: Table }
      setTablesState((current) =>
        current.status === 'ready'
          ? {
              status: 'ready',
              tables: isEditing
                ? sortTables(
                    current.tables.map((table) =>
                      table.id === body.table.id ? body.table : table,
                    ),
                  )
                : sortTables([...current.tables, body.table]),
            }
          : current,
      )
      if (isEditing) {
        if (selectedId === body.table.id) {
          setQrState(null)
          setQrAttempt((attempt) => attempt + 1)
        }
        setActionNotice({ kind: 'status', message: 'Table updated.' })
      } else {
        setSelectedId(body.table.id)
        setQrState(null)
        setQrNotice(null)
        setActionNotice({ kind: 'status', message: 'Table added.' })
      }
      resetPrintAllSheet()
      resetForm()
    } catch {
      setFormError(isEditing ? 'Could not update table.' : 'Could not add table.')
    } finally {
      setSubmitting(false)
    }
  }

  function parseBulkInputs(): { start: number; count: number } | { error: string } {
    const startText = bulkStart.trim()
    if (!/^\d+$/.test(startText)) {
      return { error: 'Starting number must be a whole number of at least 1.' }
    }
    const start = Number(startText)
    if (!Number.isSafeInteger(start) || start < 1) {
      return { error: 'Starting number must be a whole number of at least 1.' }
    }
    const countText = bulkCount.trim()
    const countError = `Table count must be a whole number between 1 and ${BULK_MAX_COUNT}.`
    if (!/^\d+$/.test(countText)) {
      return { error: countError }
    }
    const count = Number(countText)
    if (!Number.isSafeInteger(count) || count < 1 || count > BULK_MAX_COUNT) {
      return { error: countError }
    }
    if (!Number.isSafeInteger(start + count - 1)) {
      return { error: 'Starting number is too large for the selected table count.' }
    }
    return { start, count }
  }

  async function handleBulkSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault()
    if (bulkSubmitting) return
    setActionNotice(null)
    setBulkError(null)
    const parsed = parseBulkInputs()
    if ('error' in parsed) {
      setBulkError(parsed.error)
      return
    }
    resetPrintAllSheet()
    setBulkSubmitting(true)
    let createdCount = 0
    let lastCreated: Table | null = null
    let failure: { label: string; message: string } | null = null
    try {
      for (let offset = 0; offset < parsed.count; offset += 1) {
        const tableLabel = String(parsed.start + offset)
        try {
          const response = await fetch('/api/admin/tables', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({ label: tableLabel }),
          })
          if (redirectIfUnauthorized(response)) return
          if (!response.ok) {
            failure = {
              label: tableLabel,
              message: await errorDetail(response, 'Could not add table.'),
            }
            break
          }
          const body = (await response.json()) as { table: Table }
          createdCount += 1
          lastCreated = body.table
          setTablesState((current) =>
            current.status === 'ready'
              ? {
                  status: 'ready',
                  tables: sortTables([...current.tables, body.table]),
                }
              : current,
          )
        } catch {
          failure = { label: tableLabel, message: 'Could not add table.' }
          break
        }
      }
    } finally {
      setBulkSubmitting(false)
    }
    if (lastCreated !== null) {
      setSelectedId(lastCreated.id)
      setQrState(null)
      setQrNotice(null)
    }
    if (failure !== null) {
      setBulkError(
        createdCount > 0
          ? `Created ${createdCount} ${
              createdCount === 1 ? 'table' : 'tables'
            }, then stopped at Table ${failure.label}: ${failure.message}`
          : `Could not add Table ${failure.label}: ${failure.message}`,
      )
      return
    }
    setActionNotice({
      kind: 'status',
      message: `Created ${createdCount} ${createdCount === 1 ? 'table' : 'tables'}.`,
    })
  }

  function resetPrintAllSheet() {
    printAllRequestRef.current += 1
    printAllPendingRef.current = false
    setPrintAllState({ status: 'idle' })
  }

  async function handlePrintAll() {
    if (printAllState.status === 'loading') return
    setActionNotice(null)
    setBulkError(null)
    const activeTables = tables.filter((table) => table.is_active)
    if (activeTables.length === 0) {
      resetPrintAllSheet()
      setPrintAllState({ status: 'empty' })
      return
    }
    resetPrintAllSheet()
    const requestId = printAllRequestRef.current
    setPrintAllState({ status: 'loading' })
    printAllPendingRef.current = true
    const cards: QrData[] = []
    const skipped: string[] = []
    for (const table of activeTables) {
      try {
        const response = await fetch(
          `/api/admin/tables/${encodeURIComponent(table.id)}/qr`,
        )
        if (requestId !== printAllRequestRef.current) return
        if (redirectIfUnauthorized(response)) {
          printAllPendingRef.current = false
          return
        }
        if (!response.ok) {
          skipped.push(table.label)
          continue
        }
        const card = (await response.json()) as QrData
        if (requestId !== printAllRequestRef.current) return
        cards.push(card)
      } catch {
        if (requestId !== printAllRequestRef.current) return
        skipped.push(table.label)
      }
    }
    if (requestId !== printAllRequestRef.current) return
    if (cards.length === 0) {
      printAllPendingRef.current = false
      setPrintAllState({
        status: 'error',
        message: 'Could not load QR codes for any active tables.',
      })
      return
    }
    setPrintAllState({ status: 'ready', cards, skipped })
  }

  function handlePrintCard() {
    printAllRequestRef.current += 1
    printAllPendingRef.current = false
    if (printAllState.status !== 'idle') {
      flushSync(() => setPrintAllState({ status: 'idle' }))
    }
    window.print()
  }

  async function handleDeactivate(table: Table) {
    const name = displayName(table)
    if (
      !window.confirm(
        `Deactivate ${name}? Its QR code will stop working. Tables with active orders can't be deactivated.`,
      )
    ) {
      return
    }
    if (busyId !== null) return
    setActionNotice(null)
    setQrNotice(null)
    setBusyId(table.id)
    try {
      const response = await fetch(
        `/api/admin/tables/${encodeURIComponent(table.id)}`,
        { method: 'DELETE' },
      )
      if (redirectIfUnauthorized(response)) return
      if (!response.ok) {
        setActionNotice({
          kind: 'error',
          message: await errorDetail(response, 'Could not deactivate table.'),
        })
        return
      }
      setTablesState((current) =>
        current.status === 'ready'
          ? {
              status: 'ready',
              tables: current.tables.map((item) =>
                item.id === table.id ? { ...item, is_active: false } : item,
              ),
            }
          : current,
      )
      setQrState((current) =>
        current !== null && current.tableId === table.id ? null : current,
      )
      if (editingId === table.id) resetForm()
      resetPrintAllSheet()
      setActionNotice({ kind: 'status', message: 'Table deactivated.' })
    } catch {
      setActionNotice({ kind: 'error', message: 'Could not deactivate table.' })
    } finally {
      setBusyId(null)
    }
  }

  async function handleReactivate(table: Table) {
    if (busyId !== null) return
    setActionNotice(null)
    setQrNotice(null)
    setBusyId(table.id)
    try {
      const response = await fetch(
        `/api/admin/tables/${encodeURIComponent(table.id)}`,
        {
          method: 'PATCH',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ is_active: true }),
        },
      )
      if (redirectIfUnauthorized(response)) return
      if (!response.ok) {
        setActionNotice({
          kind: 'error',
          message: await errorDetail(response, 'Could not reactivate table.'),
        })
        return
      }
      const body = (await response.json()) as { table: Table }
      setTablesState((current) =>
        current.status === 'ready'
          ? {
              status: 'ready',
              tables: current.tables.map((item) =>
                item.id === body.table.id ? body.table : item,
              ),
            }
          : current,
      )
      if (selectedId === body.table.id) {
        setQrState(null)
        setQrAttempt((attempt) => attempt + 1)
      }
      resetPrintAllSheet()
      setActionNotice({ kind: 'status', message: 'Table reactivated.' })
    } catch {
      setActionNotice({ kind: 'error', message: 'Could not reactivate table.' })
    } finally {
      setBusyId(null)
    }
  }

  async function handleRotate(table: Table) {
    const name = displayName(table)
    if (
      !window.confirm(
        `Rotate the QR code for ${name}? Old printed codes will stop working immediately. Tables with active orders can't be rotated.`,
      )
    ) {
      return
    }
    if (busyId !== null) return
    setQrNotice(null)
    setActionNotice(null)
    setBusyId(table.id)
    try {
      const response = await fetch(
        `/api/admin/tables/${encodeURIComponent(table.id)}/qr/rotate`,
        { method: 'POST' },
      )
      if (redirectIfUnauthorized(response)) return
      if (!response.ok) {
        setQrNotice({
          kind: 'error',
          message: await errorDetail(response, 'Could not rotate QR code.'),
          tableId: table.id,
        })
        return
      }
      const body = (await response.json()) as { table: Table }
      setTablesState((current) =>
        current.status === 'ready'
          ? {
              status: 'ready',
              tables: current.tables.map((item) =>
                item.id === body.table.id ? body.table : item,
              ),
            }
          : current,
      )
      setQrState((current) =>
        current !== null && current.tableId === body.table.id ? null : current,
      )
      setQrAttempt((attempt) => attempt + 1)
      resetPrintAllSheet()
      setQrNotice({
        kind: 'status',
        message: 'QR code rotated. Old printed codes no longer work.',
        tableId: body.table.id,
      })
    } catch {
      setQrNotice({
        kind: 'error',
        message: 'Could not rotate QR code.',
        tableId: table.id,
      })
    } finally {
      setBusyId(null)
    }
  }

  const tables = tablesState.status === 'ready' ? tablesState.tables : []

  return (
    <main
      className={`admin-table-qr${
        printAllState.status === 'ready' ? ' printing-all-qr' : ''
      }`}
    >
      <p className="back-link">
        <Link to="/admin">Back to admin</Link>
      </p>
      <h1>{isQrRoute ? 'Table QR codes' : 'Tables'}</h1>
      <p className="helper">
        Add and edit tables, manage active status, and generate or print each table&apos;s
        QR code.
      </p>

      {tablesState.status === 'loading' && (
        <p className="loading">Loading tables…</p>
      )}

      {tablesState.status === 'error' && (
        <div className="load-error">
          <p role="alert">Could not load tables.</p>
          <button type="button" onClick={retryTables}>
            Retry
          </button>
        </div>
      )}

      {tablesState.status === 'ready' && (
        <>
          {actionNotice !== null && (
            <p
              className={actionNotice.kind === 'error' ? 'error' : 'notice'}
              role={actionNotice.kind === 'error' ? 'alert' : 'status'}
              aria-live="polite"
            >
              {actionNotice.message}
            </p>
          )}

          <div className="table-qr-layout">
            <div className="table-management">
              <form className="table-form" onSubmit={handleSubmit} noValidate>
                <h2>
                  {editingTable ? `Edit ${displayName(editingTable)}` : 'Add a table'}
                </h2>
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
                    Shown on the QR card and in the order queue, for example 4 or Patio.
                  </p>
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

              <form className="table-form bulk-create-form" onSubmit={handleBulkSubmit} noValidate>
                <h2>Bulk create</h2>
                <div className="bulk-fields">
                  <div className="field">
                    <label htmlFor="bulk-start">Starting number</label>
                    <input
                      id="bulk-start"
                      type="number"
                      inputMode="numeric"
                      min={1}
                      step={1}
                      value={bulkStart}
                      aria-describedby="bulk-create-hint"
                      onChange={(event) => {
                        setBulkStart(event.target.value)
                        setBulkError(null)
                      }}
                    />
                  </div>
                  <div className="field">
                    <label htmlFor="bulk-count">Number of tables</label>
                    <input
                      id="bulk-count"
                      type="number"
                      inputMode="numeric"
                      min={1}
                      max={BULK_MAX_COUNT}
                      step={1}
                      value={bulkCount}
                      aria-describedby="bulk-create-hint"
                      onChange={(event) => {
                        setBulkCount(event.target.value)
                        setBulkError(null)
                      }}
                    />
                  </div>
                </div>
                <p id="bulk-create-hint" className="field-hint">
                  Creates sequential labels such as 1–20 (up to {BULK_MAX_COUNT} tables at a
                  time).
                </p>
                {bulkError !== null && (
                  <p className="error" role="alert">
                    {bulkError}
                  </p>
                )}
                <div className="form-actions">
                  <button type="submit" disabled={bulkSubmitting}>
                    Create tables
                  </button>
                </div>
              </form>

              <section className="print-all-controls" aria-label="Print all QR cards">
                <h2>Print all QR cards</h2>
                <p className="field-hint">
                  Creates one printable card for every active table.
                </p>
                <button
                  type="button"
                  disabled={printAllState.status === 'loading'}
                  onClick={() => void handlePrintAll()}
                >
                  Print all QR cards
                </button>
                {printAllState.status === 'loading' && (
                  <p className="loading" role="status">
                    Loading QR codes for all tables…
                  </p>
                )}
                {printAllState.status === 'empty' && (
                  <p className="empty" role="status">
                    No active tables to print.
                  </p>
                )}
                {printAllState.status === 'error' && (
                  <p className="error" role="alert">
                    {printAllState.message}
                  </p>
                )}
                {printAllState.status === 'ready' &&
                  printAllState.skipped.length > 0 && (
                    <p className="notice" role="status">
                      Skipped QR codes for{' '}
                      {printAllState.skipped.map((label) => `Table ${label}`).join(', ')}.
                    </p>
                  )}
              </section>

              <section className="table-list" aria-label="Tables list">
                {tables.length === 0 ? (
                  <p className="empty">
                    No tables yet. Add your first table to generate a QR code.
                  </p>
                ) : (
                  <fieldset className="table-qr-selector">
                    <legend>Tables</legend>
                    <div className="table-qr-options">
                      {tables.map((table) => {
                        const name = displayName(table)
                        return (
                          <div
                            key={table.id}
                            className={`table-row${table.is_active ? '' : ' is-inactive'}`}
                          >
                            <label className="table-qr-option">
                              <input
                                type="radio"
                                name="table-qr"
                                value={table.id}
                                aria-label={`${name}${table.is_active ? '' : ' (inactive)'}`}
                                checked={selectedId === table.id}
                                onChange={() => selectTable(table.id)}
                              />
                              <span className="table-name">{name}</span>
                              <span
                                className={`table-badge ${
                                  table.is_active ? 'badge-active' : 'badge-inactive'
                                }`}
                              >
                                {table.is_active ? 'Active' : 'Inactive'}
                              </span>
                              <span
                                className={`table-badge ${
                                  table.is_active ? 'badge-qr' : 'badge-inactive'
                                }`}
                              >
                                {table.is_active ? 'QR ready' : 'QR disabled'}
                              </span>
                            </label>
                            <div className="table-row-actions">
                              <button
                                type="button"
                                className="secondary"
                                aria-label={`Edit ${name}`}
                                onClick={() => startEdit(table)}
                              >
                                Edit
                              </button>
                              {table.is_active ? (
                                <button
                                  type="button"
                                  className="danger"
                                  aria-label={`Deactivate ${name}`}
                                  disabled={busyId === table.id}
                                  onClick={() => void handleDeactivate(table)}
                                >
                                  Deactivate
                                </button>
                              ) : (
                                <button
                                  type="button"
                                  className="secondary"
                                  aria-label={`Reactivate ${name}`}
                                  disabled={busyId === table.id}
                                  onClick={() => void handleReactivate(table)}
                                >
                                  Reactivate
                                </button>
                              )}
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  </fieldset>
                )}
              </section>
            </div>

            {tables.length > 0 && (
              <section className="table-qr-panel" aria-label="Table QR code">
                {qrStatus === 'idle' && (
                  <p className="empty">Select a table to preview its QR code.</p>
                )}
                {qrStatus === 'loading' && (
                  <p className="loading">Loading QR code…</p>
                )}
                {qrStatus === 'error' && (
                  <div className="load-error">
                    <p role="alert">Could not generate QR code.</p>
                    <button type="button" onClick={retryQr}>
                      Retry
                    </button>
                  </div>
                )}
                {qrStatus === 'inactive' && selectedTable && (
                  <p className="inactive-notice">
                    {displayName(selectedTable)} is inactive — reactivate it to generate a
                    QR code.
                  </p>
                )}
                {qrStatus === 'ready' && selectedTable && qrData !== null && (
                  <>
                    <article
                      className="table-qr-card"
                      aria-label={`QR code card for ${qrRef(selectedTable)}`}
                    >
                      <p className="table-qr-kicker">Scan to order</p>
                      <h2>{displayName(selectedTable)}</h2>
                      <div className="table-qr-image">
                        <img
                          src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(qrData.svg)}`}
                          alt={`QR code for ${qrRef(selectedTable)}`}
                        />
                      </div>
                      <p className="table-qr-url">{qrData.url}</p>
                      <p className="table-qr-instructions">
                        Point your phone camera at the code to open this table&apos;s
                        menu.
                      </p>
                    </article>
                    <p className="table-qr-warning" id="table-qr-rotate-warning">
                      Rotating this QR code replaces it everywhere. Old printed codes stop
                      working immediately. Tables with active orders can&apos;t be rotated.
                    </p>
                    <div className="table-qr-controls">
                      <a
                        className="table-qr-action"
                        href={`/api/admin/tables/${encodeURIComponent(selectedTable.id)}/qr?format=svg&download=1`}
                        download
                        aria-label={`Download SVG QR code for ${qrRef(selectedTable)}`}
                      >
                        Download SVG
                      </a>
                      <a
                        className="table-qr-action"
                        href={`/api/admin/tables/${encodeURIComponent(selectedTable.id)}/qr?format=png&download=1`}
                        download
                        aria-label={`Download PNG QR code for ${qrRef(selectedTable)}`}
                      >
                        Download PNG
                      </a>
                      <button
                        type="button"
                        className="table-qr-action"
                        aria-label={`Print card for ${qrRef(selectedTable)}`}
                        onClick={handlePrintCard}
                      >
                        Print card
                      </button>
                      <button
                        type="button"
                        className="table-qr-action danger"
                        aria-label={`Rotate QR code for ${qrRef(selectedTable)}`}
                        aria-describedby="table-qr-rotate-warning"
                        disabled={busyId === selectedTable.id}
                        onClick={() => void handleRotate(selectedTable)}
                      >
                        Rotate QR code
                      </button>
                    </div>
                    {selectedQrNotice !== null && (
                      <p
                        className={selectedQrNotice.kind === 'error' ? 'error' : 'notice'}
                        role={selectedQrNotice.kind === 'error' ? 'alert' : 'status'}
                        aria-live="polite"
                      >
                        {selectedQrNotice.message}
                      </p>
                    )}
                  </>
                )}
              </section>
            )}
          </div>

          {printAllState.status === 'ready' && (
            <section className="print-all-sheet" aria-label="Print all table QR cards">
              <h2>All table QR cards</h2>
              <div className="print-all-grid">
                {printAllState.cards.map((card) => (
                  <article
                    key={card.table.id}
                    className="table-qr-card print-all-card"
                    aria-label={`QR code card for table ${card.table.label}`}
                  >
                    <p className="table-qr-kicker">Scan to order</p>
                    <h2>Table {card.table.label}</h2>
                    <div className="table-qr-image">
                      <img
                        src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(card.svg)}`}
                        alt={`QR code for table ${card.table.label}`}
                      />
                    </div>
                    <p className="table-qr-url">{card.url}</p>
                  </article>
                ))}
              </div>
            </section>
          )}
        </>
      )}
    </main>
  )
}
