import { useEffect, useState } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { adminLoginPath } from '../adminLoginRedirect'
import { usePageTitle } from '../usePageTitle'
import './AdminTableQrPage.css'

export const path = '/admin/tables/qr'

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

export default function AdminTableQrPage() {
  usePageTitle('Table QR codes')
  const navigate = useNavigate()
  const location = useLocation()
  const [tablesState, setTablesState] = useState<TablesState>({ status: 'loading' })
  const [selectedId, setSelectedId] = useState<string | null>(null)
  const [loadAttempt, setLoadAttempt] = useState(0)
  const [qrState, setQrState] = useState<QrState | null>(null)
  const [qrAttempt, setQrAttempt] = useState(0)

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

  const selectedTable =
    tablesState.status === 'ready'
      ? (tablesState.tables.find((table) => table.id === selectedId) ?? null)
      : null
  const selectedTableId = selectedTable?.id ?? null
  const selectedTableActive = selectedTable?.is_active ?? false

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

  function selectTable(tableId: string) {
    setQrState(null)
    setSelectedId(tableId)
  }

  function retryTables() {
    setTablesState({ status: 'loading' })
    setLoadAttempt((attempt) => attempt + 1)
  }

  function retryQr() {
    setQrState(null)
    setQrAttempt((attempt) => attempt + 1)
  }

  return (
    <main className="admin-table-qr">
      <p className="back-link">
        <Link to="/admin">Back to admin</Link>
      </p>
      <h1>Table QR codes</h1>
      <p className="helper">
        Every active table has its own QR code that opens the menu for that table.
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

      {tablesState.status === 'ready' && tablesState.tables.length === 0 && (
        <p className="empty">No tables yet.</p>
      )}

      {tablesState.status === 'ready' && tablesState.tables.length > 0 && (
        <div className="table-qr-layout">
          <fieldset className="table-qr-selector">
            <legend>Tables</legend>
            <div className="table-qr-options">
              {tablesState.tables.map((table) => (
                <label
                  key={table.id}
                  className={`table-qr-option${table.is_active ? '' : ' is-inactive'}`}
                >
                  <input
                    type="radio"
                    name="table-qr"
                    value={table.id}
                    aria-label={`Table ${table.label}${table.is_active ? '' : ' (inactive)'}`}
                    checked={selectedId === table.id}
                    onChange={() => selectTable(table.id)}
                  />
                  <span>Table {table.label}</span>
                  {!table.is_active && (
                    <span className="table-qr-badge">Inactive</span>
                  )}
                </label>
              ))}
            </div>
          </fieldset>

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
                Table {selectedTable.label} is inactive — reactivate it to generate a
                QR code.
              </p>
            )}
            {qrStatus === 'ready' && selectedTable && qrData !== null && (
              <>
                <article
                  className="table-qr-card"
                  aria-label={`QR code card for table ${selectedTable.label}`}
                >
                  <p className="table-qr-kicker">Scan to order</p>
                  <h2>Table {selectedTable.label}</h2>
                  <div className="table-qr-image">
                    <img
                      src={`data:image/svg+xml;charset=utf-8,${encodeURIComponent(qrData.svg)}`}
                      alt={`QR code for table ${selectedTable.label}`}
                    />
                  </div>
                  <p className="table-qr-url">{qrData.url}</p>
                  <p className="table-qr-instructions">
                    Point your phone camera at the code to open this table&apos;s
                    menu.
                  </p>
                </article>
                <div className="table-qr-controls">
                  <a
                    className="table-qr-action"
                    href={`/api/admin/tables/${encodeURIComponent(selectedTable.id)}/qr?format=svg&download=1`}
                    download
                    aria-label={`Download SVG QR code for table ${selectedTable.label}`}
                  >
                    Download SVG
                  </a>
                  <a
                    className="table-qr-action"
                    href={`/api/admin/tables/${encodeURIComponent(selectedTable.id)}/qr?format=png&download=1`}
                    download
                    aria-label={`Download PNG QR code for table ${selectedTable.label}`}
                  >
                    Download PNG
                  </a>
                  <button
                    type="button"
                    className="table-qr-action"
                    aria-label={`Print card for table ${selectedTable.label}`}
                    onClick={() => window.print()}
                  >
                    Print card
                  </button>
                </div>
              </>
            )}
          </section>
        </div>
      )}
    </main>
  )
}
