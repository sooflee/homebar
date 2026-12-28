import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, describe, expect, it, vi } from 'vitest'
import AdminTablesPage from '../pages/AdminTablesPage'

type AdminTable = {
  id: string
  label: string
  number: string
  qr_token: string | null
  is_active: boolean
  created_at: string
  updated_at: string
}

function table(overrides: Partial<AdminTable> = {}): AdminTable {
  return {
    id: 'tbl-1',
    label: 'Table 1',
    number: '1',
    qr_token: 'token-one',
    is_active: true,
    created_at: '2026-12-21T12:00:00Z',
    updated_at: '2026-12-21T12:00:00Z',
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

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/admin/tables']}>
      <Routes>
        <Route path="/admin/tables" element={<AdminTablesPage />} />
        <Route path="/login" element={<p>Login screen</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

function installFetch(initial: AdminTable[] = []) {
  let tables = [...initial]
  let rotations = 0
  const mockFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = init?.method ?? 'GET'
    if (url === '/api/admin/tables' && method === 'GET') {
      return jsonResponse({ tables })
    }
    if (url === '/api/admin/tables' && method === 'POST') {
      const body = JSON.parse(String(init?.body)) as { label: string; number: string }
      const created = table({
        id: 'tbl-created',
        label: body.label,
        number: body.number,
        qr_token: 'token-created',
      })
      tables = [...tables, created]
      return jsonResponse({ table: created }, 201)
    }
    const detail = url.match(/^\/api\/admin\/tables\/([^/]+)$/)
    if (detail && method === 'PATCH') {
      const body = JSON.parse(String(init?.body)) as { label: string; number: string }
      const index = tables.findIndex((item) => item.id === detail[1])
      if (index === -1) return jsonResponse({ detail: 'Table not found' }, 404)
      const updated = { ...tables[index], ...body, updated_at: '2026-12-21T13:00:00Z' }
      tables = tables.map((item, i) => (i === index ? updated : item))
      return jsonResponse({ table: updated })
    }
    if (detail && method === 'DELETE') {
      const index = tables.findIndex((item) => item.id === detail[1])
      if (index === -1) return jsonResponse({ detail: 'Table not found' }, 404)
      tables = tables.map((item, i) =>
        i === index ? { ...item, is_active: false, updated_at: '2026-12-21T13:00:00Z' } : item,
      )
      return { ok: true, status: 204, json: async () => ({}) }
    }
    const rotate = url.match(/^\/api\/admin\/tables\/([^/]+)\/qr\/rotate$/)
    if (rotate && method === 'POST') {
      rotations += 1
      const index = tables.findIndex((item) => item.id === rotate[1])
      if (index === -1) return jsonResponse({ detail: 'Table not found' }, 404)
      const updated = {
        ...tables[index],
        qr_token: `token-rotated-${rotations}`,
        updated_at: '2026-12-21T13:00:00Z',
      }
      tables = tables.map((item, i) => (i === index ? updated : item))
      return jsonResponse({ table: updated })
    }
    throw new Error(`Unexpected fetch: ${method} ${url}`)
  })
  vi.stubGlobal('fetch', mockFetch)
  return mockFetch
}

afterEach(() => {
  document.title = 'Opentap'
  vi.restoreAllMocks()
})

describe('AdminTablesPage', () => {
  it('shows loading, empty state, and page title', async () => {
    let release!: () => void
    const gate = new Promise<void>((resolve) => {
      release = resolve
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => {
        await gate
        return jsonResponse({ tables: [] })
      }),
    )

    renderPage()
    expect(document.title).toBe('Tables — Opentap')
    expect(screen.getByText('Loading tables…')).toBeTruthy()

    release()
    expect(await screen.findByText('No tables yet. Add your first table to generate a QR code.')).toBeTruthy()
  })

  it('validates the label and creates a table', async () => {
    const fetchMock = installFetch()
    renderPage()
    await screen.findByText('No tables yet. Add your first table to generate a QR code.')

    fireEvent.click(screen.getByRole('button', { name: 'Add table' }))
    expect(screen.getByRole('alert').textContent).toBe('Table label is required.')
    expect(
      fetchMock.mock.calls.some(
        ([, init]) => (init as RequestInit | undefined)?.method === 'POST',
      ),
    ).toBe(false)

    fireEvent.change(screen.getByLabelText('Table label'), {
      target: { value: '  Table 12  ' },
    })
    fireEvent.change(screen.getByLabelText('Table number (optional)'), {
      target: { value: ' 12 ' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Add table' }))

    expect(await screen.findByText('Table added.')).toBeTruthy()
    const postCall = fetchMock.mock.calls.find(
      ([url, init]) =>
        url === '/api/admin/tables' && (init as RequestInit | undefined)?.method === 'POST',
    )
    expect(postCall).toBeTruthy()
    expect(JSON.parse(String((postCall![1] as RequestInit).body))).toEqual({
      label: 'Table 12',
      number: '12',
    })
    const row = screen.getByRole('listitem')
    expect(within(row).getByText('Table 12')).toBeTruthy()
    expect(within(row).getByText('Active')).toBeTruthy()
    expect(within(row).getByText('QR active')).toBeTruthy()
    expect(within(row).getByText('/t/token-created')).toBeTruthy()
  })

  it('edits a table and can cancel editing', async () => {
    const fetchMock = installFetch([table()])
    renderPage()
    await screen.findByText('Table 1')

    const editButton = await screen.findByRole('button', { name: 'Edit Table 1' })
    fireEvent.click(editButton)
    const labelInput = screen.getByLabelText('Table label') as HTMLInputElement
    expect(labelInput.value).toBe('Table 1')
    expect(screen.getByRole('heading', { name: 'Edit Table 1' })).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.getByRole('heading', { name: 'Add a table' })).toBeTruthy()
    expect(labelInput.value).toBe('')

    fireEvent.click(screen.getByRole('button', { name: 'Edit Table 1' }))
    fireEvent.change(screen.getByLabelText('Table label'), { target: { value: 'Window 1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))

    expect(await screen.findByText('Table updated.')).toBeTruthy()
    const patchCall = fetchMock.mock.calls.find(
      ([, init]) => (init as RequestInit | undefined)?.method === 'PATCH',
    )
    expect(patchCall?.[0]).toBe('/api/admin/tables/tbl-1')
    expect(JSON.parse(String((patchCall![1] as RequestInit).body))).toEqual({
      label: 'Window 1',
      number: '1',
    })
    expect(screen.getByText('Window 1')).toBeTruthy()
  })

  it('deactivates a table only after confirmation', async () => {
    const fetchMock = installFetch([table()])
    const confirmMock = vi.spyOn(window, 'confirm').mockReturnValue(false)
    renderPage()
    await screen.findByText('Table 1')

    fireEvent.click(screen.getByRole('button', { name: 'Deactivate Table 1' }))
    expect(confirmMock).toHaveBeenCalledWith(
      'Deactivate Table 1? Its QR code will stop working.',
    )
    expect(
      fetchMock.mock.calls.some(
        ([, init]) => (init as RequestInit | undefined)?.method === 'DELETE',
      ),
    ).toBe(false)

    confirmMock.mockReturnValue(true)
    fireEvent.click(screen.getByRole('button', { name: 'Deactivate Table 1' }))

    expect(await screen.findByText('Table deactivated.')).toBeTruthy()
    expect(screen.getByText('Inactive')).toBeTruthy()
    expect(screen.getByText('QR disabled')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Show QR code for Table 1' })).toBeNull()
  })

  it('previews, downloads, prints, and rotates a QR code with warning', async () => {
    const fetchMock = installFetch([table()])
    const printMock = vi.fn()
    Object.defineProperty(window, 'print', { value: printMock, configurable: true })
    const confirmMock = vi.spyOn(window, 'confirm').mockReturnValue(false)
    renderPage()
    await screen.findByText('Table 1')

    fireEvent.click(screen.getByRole('button', { name: 'Show QR code for Table 1' }))
    const dialog = screen.getByRole('dialog', { name: 'QR code for Table 1' })
    expect(within(dialog).getByRole('heading', { name: 'QR code for Table 1' })).toBeTruthy()
    const preview = within(dialog).getByRole('img', { name: 'QR code for Table 1' })
    expect(preview.querySelector('img')?.getAttribute('src')).toContain(
      '/api/admin/tables/tbl-1/qr.svg',
    )
    expect(within(dialog).getByText('/t/token-one')).toBeTruthy()
    const download = within(dialog).getByRole('link', { name: 'Download PNG' })
    expect(download.getAttribute('href')).toContain('/api/admin/tables/tbl-1/qr.png')
    expect(download.getAttribute('download')).toBe('table-1-qr.png')
    expect(within(dialog).getByText(/[Oo]ld printed codes stop working/)).toBeTruthy()

    fireEvent.click(within(dialog).getByRole('button', { name: 'Print QR' }))
    expect(printMock).toHaveBeenCalledTimes(1)

    fireEvent.click(within(dialog).getByRole('button', { name: 'Rotate QR code' }))
    expect(confirmMock).toHaveBeenCalledWith(
      'Rotate the QR code for Table 1? Old printed codes will stop working immediately.',
    )
    expect(
      fetchMock.mock.calls.some(([url]) => String(url).endsWith('/qr/rotate')),
    ).toBe(false)

    confirmMock.mockReturnValue(true)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Rotate QR code' }))
    expect(
      await within(dialog).findByText('QR code rotated. Old printed codes no longer work.'),
    ).toBeTruthy()
    expect(within(dialog).getByRole('status').textContent).toBe(
      'QR code rotated. Old printed codes no longer work.',
    )
    await waitFor(() => {
      expect(within(dialog).getByText('/t/token-rotated-1')).toBeTruthy()
    })
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) =>
          String(url) === '/api/admin/tables/tbl-1/qr/rotate' &&
          (init as RequestInit | undefined)?.method === 'POST',
      ),
    ).toBe(true)

    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('shows rotate errors inside the QR dialog', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method ?? 'GET'
        if (url === '/api/admin/tables' && method === 'GET') {
          return jsonResponse({ tables: [table()] })
        }
        if (url === '/api/admin/tables/tbl-1/qr/rotate' && method === 'POST') {
          return jsonResponse({ detail: 'QR rotation unavailable' }, 500)
        }
        throw new Error(`Unexpected fetch: ${method} ${url}`)
      }),
    )
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderPage()
    await screen.findByText('Table 1')

    fireEvent.click(screen.getByRole('button', { name: 'Show QR code for Table 1' }))
    const dialog = screen.getByRole('dialog', { name: 'QR code for Table 1' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Rotate QR code' }))

    const alert = await within(dialog).findByRole('alert')
    expect(alert.textContent).toBe('QR rotation unavailable')
  })

  it('keeps the QR dialog closed when a late rotate response arrives', async () => {
    let releaseRotate!: () => void
    const rotateGate = new Promise<void>((resolve) => {
      releaseRotate = resolve
    })
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (url === '/api/admin/tables' && method === 'GET') {
        return jsonResponse({ tables: [table()] })
      }
      if (url === '/api/admin/tables/tbl-1/qr/rotate' && method === 'POST') {
        await rotateGate
        return jsonResponse({ table: table({ qr_token: 'token-late' }) })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    vi.spyOn(window, 'confirm').mockReturnValue(true)
    renderPage()
    await screen.findByText('Table 1')

    fireEvent.click(screen.getByRole('button', { name: 'Show QR code for Table 1' }))
    const dialog = screen.getByRole('dialog', { name: 'QR code for Table 1' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Rotate QR code' }))
    await waitFor(() => {
      expect(
        fetchMock.mock.calls.some(([url]) => String(url).endsWith('/qr/rotate')),
      ).toBe(true)
    })

    fireEvent.click(within(dialog).getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()

    releaseRotate()
    expect(await screen.findByText('/t/token-late')).toBeTruthy()
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('generates a QR code for an active table without one', async () => {
    const fetchMock = installFetch([table({ qr_token: null })])
    renderPage()
    await screen.findByText('Table 1')

    expect(screen.getByText('QR not generated')).toBeTruthy()
    expect(screen.getByText('No QR code yet.')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Generate QR code for Table 1' }))

    expect(await screen.findByText('QR code generated.')).toBeTruthy()
    expect(screen.getByText('QR active')).toBeTruthy()
    expect(screen.getByText('/t/token-rotated-1')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Generate QR code for Table 1' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Show QR code for Table 1' })).toBeTruthy()
    expect(
      fetchMock.mock.calls.some(
        ([url, init]) =>
          String(url) === '/api/admin/tables/tbl-1/qr/rotate' &&
          (init as RequestInit | undefined)?.method === 'POST',
      ),
    ).toBe(true)
  })

  it('shows backend validation errors and retries a failed load', async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new Error('network down'))
      .mockResolvedValueOnce(jsonResponse({ tables: [table()] }))
      .mockResolvedValueOnce(
        jsonResponse({ detail: 'A table with this label already exists' }, 409),
      )
    vi.stubGlobal('fetch', fetchMock)
    renderPage()

    expect((await screen.findByRole('alert')).textContent).toBe('Could not load tables')
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
    await screen.findByText('Table 1')

    fireEvent.change(screen.getByLabelText('Table label'), { target: { value: 'Table 1' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add table' }))
    expect((await screen.findByRole('alert')).textContent).toBe(
      'A table with this label already exists',
    )
  })

  it('redirects to login when the session expires', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => jsonResponse({ detail: 'Not authenticated' }, 401)),
    )
    renderPage()
    expect(await screen.findByText('Login screen')).toBeTruthy()
  })
})
