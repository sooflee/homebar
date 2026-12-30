import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import AdminTablesPage from '../pages/AdminTablesPage'

type AdminTable = {
  id: string
  label: string
  qr_token: string
  is_active: boolean
  created_at: string
  updated_at: string
}

const NOW = '2026-12-28T12:00:00Z'

function table(overrides: Partial<AdminTable> = {}): AdminTable {
  return {
    id: 't-4',
    label: '4',
    qr_token: 'token-4',
    is_active: true,
    created_at: NOW,
    updated_at: NOW,
    ...overrides,
  }
}

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  }
}

function qrPayload(target: AdminTable) {
  return {
    table: { id: target.id, label: target.label, is_active: target.is_active },
    url: `https://app.example/t/${target.qr_token}`,
    svg:
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 29 29" role="img">' +
      `<title>QR code for table ${target.label}</title>` +
      '<path d="M0,0h1v1h-1z"/></svg>',
  }
}

function renderPage(pathname = '/admin/tables') {
  return render(
    <MemoryRouter initialEntries={[pathname]}>
      <Routes>
        <Route path="/admin/tables" element={<AdminTablesPage />} />
        <Route path="/admin/tables/qr" element={<AdminTablesPage />} />
        <Route path="/login" element={<p>Login screen</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

function requestBody(init?: RequestInit): Record<string, unknown> {
  return JSON.parse(String(init?.body)) as Record<string, unknown>
}

describe('AdminTablesPage table management', () => {
  it('lists table and QR state, validates labels, and creates a table', async () => {
    const tables = [table(), table({ id: 't-12', label: '12', qr_token: 'token-12', is_active: false })]
    const created = table({ id: 't-patio', label: 'Patio', qr_token: 'token-patio' })
    const postBodies: Record<string, unknown>[] = []
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (url === '/api/admin/tables' && method === 'GET') {
        return jsonResponse({ tables })
      }
      if (url === '/api/admin/tables' && method === 'POST') {
        postBodies.push(requestBody(init))
        return jsonResponse({ table: created }, 201)
      }
      if (url === '/api/admin/tables/t-4/qr') {
        return jsonResponse(qrPayload(tables[0]))
      }
      if (url === '/api/admin/tables/t-patio/qr') {
        return jsonResponse(qrPayload(created))
      }
      throw new Error(`Unexpected fetch ${method} ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()

    expect(await screen.findByRole('heading', { name: 'Tables' })).toBeTruthy()
    expect(document.title).toBe('Tables — Opentap')
    const list = screen.getByRole('region', { name: 'Tables list' })
    expect(within(list).getByText('QR ready')).toBeTruthy()
    expect(within(list).getByText('QR disabled')).toBeTruthy()
    expect(within(list).getByText('Active')).toBeTruthy()
    expect(within(list).getByText('Inactive')).toBeTruthy()
    const activeRadio = screen.getByRole('radio', { name: 'Table 4' }) as HTMLInputElement
    expect(activeRadio.checked).toBe(true)
    expect(
      (screen.getByRole('radio', { name: 'Table 12 (inactive)' }) as HTMLInputElement)
        .checked,
    ).toBe(false)

    fireEvent.click(screen.getByRole('button', { name: 'Add table' }))
    expect(screen.getByRole('alert').textContent).toBe('Table label is required.')
    expect(postBodies).toHaveLength(0)

    fireEvent.change(screen.getByLabelText('Table label'), {
      target: { value: '  Patio  ' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Add table' }))

    expect(await screen.findByText('Table added.')).toBeTruthy()
    expect(postBodies).toEqual([{ label: 'Patio' }])
    expect(
      (screen.getByRole('radio', { name: 'Table Patio' }) as HTMLInputElement).checked,
    ).toBe(true)
    expect(
      await screen.findByRole('img', { name: 'QR code for table Patio' }),
    ).toBeTruthy()
    expect(screen.getByText('https://app.example/t/token-patio')).toBeTruthy()
  })

  it('edits a table, surfaces duplicate-label errors, and toggles active state', async () => {
    let current = table()
    const patchBodies: Record<string, unknown>[] = []
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (url === '/api/admin/tables' && method === 'GET') {
        return jsonResponse({
          tables: [current, table({ id: 't-12', label: '12', qr_token: 'token-12', is_active: false })],
        })
      }
      if (url === '/api/admin/tables/t-4/qr') {
        return jsonResponse(qrPayload(current))
      }
      if (url === '/api/admin/tables/t-4' && method === 'PATCH') {
        const body = requestBody(init)
        patchBodies.push(body)
        if (body.label === 'Taken') {
          return jsonResponse({ detail: 'Table label already exists' }, 409)
        }
        current = {
          ...current,
          label: typeof body.label === 'string' ? body.label : current.label,
          is_active:
            typeof body.is_active === 'boolean' ? body.is_active : current.is_active,
        }
        return jsonResponse({ table: current })
      }
      if (url === '/api/admin/tables/t-4' && method === 'DELETE') {
        current = { ...current, is_active: false }
        return { ok: true, status: 204, json: async () => ({}) }
      }
      throw new Error(`Unexpected fetch ${method} ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    const confirm = vi.fn(() => false)
    vi.stubGlobal('confirm', confirm)
    renderPage()

    await screen.findByRole('img', { name: 'QR code for table 4' })
    fireEvent.click(screen.getByRole('button', { name: 'Edit Table 4' }))
    expect(screen.getByRole('heading', { name: 'Edit Table 4' })).toBeTruthy()
    expect((screen.getByLabelText('Table label') as HTMLInputElement).value).toBe('4')

    fireEvent.change(screen.getByLabelText('Table label'), {
      target: { value: 'Taken' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    expect((await screen.findByRole('alert')).textContent).toBe(
      'Table label already exists',
    )

    fireEvent.change(screen.getByLabelText('Table label'), {
      target: { value: 'Window 1' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(await screen.findByText('Table updated.')).toBeTruthy()
    expect(patchBodies).toEqual([{ label: 'Taken' }, { label: 'Window 1' }])
    expect(screen.getByRole('radio', { name: 'Table Window 1' })).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Deactivate Table Window 1' }))
    expect(confirm).toHaveBeenCalledWith(
      "Deactivate Table Window 1? Its QR code will stop working. Tables with active orders can't be deactivated.",
    )
    expect(
      fetchMock.mock.calls.some(([, init]) => init?.method === 'DELETE'),
    ).toBe(false)

    confirm.mockReturnValue(true)
    fireEvent.click(screen.getByRole('button', { name: 'Deactivate Table Window 1' }))
    expect(await screen.findByText('Table deactivated.')).toBeTruthy()
    expect(screen.getAllByText('QR disabled')).toHaveLength(2)
    expect(screen.getByRole('button', { name: 'Reactivate Table Window 1' })).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Reactivate Table Window 1' }))
    expect(await screen.findByText('Table reactivated.')).toBeTruthy()
    expect(patchBodies.at(-1)).toEqual({ is_active: true })
    expect(
      await screen.findByRole('img', { name: 'QR code for table Window 1' }),
    ).toBeTruthy()
  })

  it('confirms QR rotation, warns old codes stop working, and handles errors', async () => {
    let current = table()
    let qrGets = 0
    let rotateAttempts = 0
    const rotateBodies: string[] = []
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (url === '/api/admin/tables' && method === 'GET') {
        return jsonResponse({
          tables: [current, table({ id: 't-12', label: '12', qr_token: 'token-12', is_active: false })],
        })
      }
      if (url === '/api/admin/tables/t-4/qr' && method === 'GET') {
        qrGets += 1
        return jsonResponse(qrPayload(current))
      }
      if (url === '/api/admin/tables/t-4/qr/rotate' && method === 'POST') {
        rotateAttempts += 1
        rotateBodies.push(url)
        if (rotateAttempts === 2) {
          return jsonResponse({ detail: 'Rotation unavailable' }, 409)
        }
        current = { ...current, qr_token: 'token-rotated' }
        return jsonResponse({ table: current })
      }
      throw new Error(`Unexpected fetch ${method} ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    const confirm = vi.fn(() => false)
    vi.stubGlobal('confirm', confirm)
    renderPage()

    expect(
      await screen.findByRole('img', { name: 'QR code for table 4' }),
    ).toBeTruthy()
    expect(screen.getByText('https://app.example/t/token-4')).toBeTruthy()
    expect(
      screen.getByText(/Old printed codes stop working immediately/),
    ).toBeTruthy()

    const rotateButton = screen.getByRole('button', {
      name: 'Rotate QR code for table 4',
    })
    fireEvent.click(rotateButton)
    expect(confirm).toHaveBeenCalledWith(
      "Rotate the QR code for Table 4? Old printed codes will stop working immediately. Tables with active orders can't be rotated.",
    )
    expect(rotateBodies).toHaveLength(0)

    confirm.mockReturnValue(true)
    fireEvent.click(rotateButton)
    expect(await screen.findByText('QR code rotated. Old printed codes no longer work.')).toBeTruthy()
    expect(await screen.findByText('https://app.example/t/token-rotated')).toBeTruthy()
    expect(screen.queryByText('https://app.example/t/token-4')).toBeNull()
    expect(qrGets).toBe(2)

    fireEvent.click(screen.getByRole('button', { name: 'Rotate QR code for table 4' }))
    expect((await screen.findByRole('alert')).textContent).toBe(
      'Rotation unavailable',
    )
    expect(screen.getByText('https://app.example/t/token-rotated')).toBeTruthy()

    fireEvent.click(screen.getByRole('radio', { name: 'Table 12 (inactive)' }))
    expect(
      await screen.findByText(
        'Table 12 is inactive — reactivate it to generate a QR code.',
      ),
    ).toBeTruthy()
    expect(screen.queryByRole('img', { name: 'QR code for table 12' })).toBeNull()
    expect(fetchMock).not.toHaveBeenCalledWith('/api/admin/tables/t-12/qr')
  })

  it('shows active-order errors inline and keeps the table active with its QR unchanged', async () => {
    const current = table()
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (url === '/api/admin/tables' && method === 'GET') {
        return jsonResponse({ tables: [current] })
      }
      if (url === '/api/admin/tables/t-4/qr' && method === 'GET') {
        return jsonResponse(qrPayload(current))
      }
      if (
        url === '/api/admin/tables/t-4/qr/rotate' ||
        url === '/api/admin/tables/t-4'
      ) {
        return jsonResponse({ detail: 'Table has active orders' }, 409)
      }
      throw new Error(`Unexpected fetch ${method} ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    vi.stubGlobal('confirm', vi.fn(() => true))
    renderPage()

    expect(
      await screen.findByRole('img', { name: 'QR code for table 4' }),
    ).toBeTruthy()
    const list = screen.getByRole('region', { name: 'Tables list' })
    expect(screen.getByText('https://app.example/t/token-4')).toBeTruthy()
    expect(
      screen.getByText(/Tables with active orders can't be rotated/),
    ).toBeTruthy()

    fireEvent.click(
      screen.getByRole('button', { name: 'Rotate QR code for table 4' }),
    )
    expect((await screen.findByRole('alert')).textContent).toBe(
      'Table has active orders',
    )
    expect(screen.getByText('https://app.example/t/token-4')).toBeTruthy()
    expect(
      screen.getByRole('img', { name: 'QR code for table 4' }),
    ).toBeTruthy()
    expect(within(list).getByText('Active')).toBeTruthy()
    expect(within(list).getByText('QR ready')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Deactivate Table 4' }))
    expect((await screen.findByRole('alert')).textContent).toBe(
      'Table has active orders',
    )
    expect(within(list).getByText('Active')).toBeTruthy()
    expect(within(list).getByText('QR ready')).toBeTruthy()
    expect(screen.getByText('https://app.example/t/token-4')).toBeTruthy()
    expect(
      screen.getByRole('img', { name: 'QR code for table 4' }),
    ).toBeTruthy()
    expect(
      fetchMock.mock.calls.some(
        ([, init]) => (init?.method ?? 'GET') === 'DELETE',
      ),
    ).toBe(true)
  })

  it('does not collapse labels that already start with Table ', async () => {
    const tables = [
      table({ id: 't-4', label: '4', qr_token: 'token-4' }),
      table({ id: 't-table-4', label: 'Table 4', qr_token: 'token-table-4' }),
    ]
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url === '/api/admin/tables') return jsonResponse({ tables })
        if (url === '/api/admin/tables/t-4/qr') {
          return jsonResponse(qrPayload(tables[0]))
        }
        throw new Error(`Unexpected fetch ${url}`)
      }),
    )
    renderPage()

    const numeric = (await screen.findByRole('radio', {
      name: 'Table 4',
    })) as HTMLInputElement
    const prefixed = screen.getByRole('radio', {
      name: 'Table Table 4',
    }) as HTMLInputElement
    expect(numeric.checked).toBe(true)
    expect(prefixed.checked).toBe(false)
    expect(
      screen.getByRole('button', { name: 'Edit Table Table 4' }),
    ).toBeTruthy()
  })
})

describe('AdminTablesPage states and auth', () => {
  it('retries a load failure and shows the empty state', async () => {
    let attempts = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        attempts += 1
        if (attempts === 1) {
          return jsonResponse({ detail: 'unavailable' }, 503)
        }
        return jsonResponse({ tables: [] })
      }),
    )
    renderPage()

    expect((await screen.findByRole('alert')).textContent).toBe(
      'Could not load tables.',
    )
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    expect(
      await screen.findByText('No tables yet. Add your first table to generate a QR code.'),
    ).toBeTruthy()
    expect(screen.getByLabelText('Table label')).toBeTruthy()
  })

  it('redirects to login when the tables request is unauthorized', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ detail: 'Not authenticated' }, 401)),
    )
    renderPage()
    await waitFor(() => expect(screen.getByText('Login screen')).toBeTruthy())
  })

  it('keeps the QR-only route title and management actions on /admin/tables/qr', async () => {
    const target = table()
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url === '/api/admin/tables') return jsonResponse({ tables: [target] })
        if (url === '/api/admin/tables/t-4/qr') return jsonResponse(qrPayload(target))
        throw new Error(`Unexpected fetch ${url}`)
      }),
    )
    renderPage('/admin/tables/qr')
    expect(
      await screen.findByRole('heading', { name: 'Table QR codes' }),
    ).toBeTruthy()
    expect(document.title).toBe('Table QR codes — Opentap')
    expect(screen.getByRole('button', { name: 'Add table' })).toBeTruthy()
  })
})
