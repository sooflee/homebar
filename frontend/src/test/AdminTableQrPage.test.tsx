import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import AdminTableQrPage from '../pages/AdminTableQrPage'

const TABLES = [
  {
    id: 't-4',
    label: '4',
    qr_token: 'token-4',
    is_active: true,
    created_at: '2026-12-28T12:00:00Z',
    updated_at: '2026-12-28T12:00:00Z',
  },
  {
    id: 't-12',
    label: '12',
    qr_token: 'token-12',
    is_active: false,
    created_at: '2026-12-28T12:00:00Z',
    updated_at: '2026-12-28T12:00:00Z',
  },
]

function qrPayload() {
  return {
    table: { id: 't-4', label: '4', is_active: true },
    url: 'https://app.example/t/token-4',
    svg:
      '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 29 29" role="img" ' +
      'aria-label="QR code for table 4"><title>QR code for table 4</title>' +
      '<path d="M0,0h1v1h-1z"/></svg>',
  }
}

function mockFetch() {
  const fetchMock = vi.fn(async (url: string) => {
    if (url === '/api/admin/tables') {
      return {
        ok: true,
        status: 200,
        json: async () => ({ tables: TABLES }),
      }
    }
    if (url === '/api/admin/tables/t-4/qr') {
      return {
        ok: true,
        status: 200,
        json: async () => qrPayload(),
      }
    }
    throw new Error(`Unexpected fetch ${url}`)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/admin/tables/qr']}>
      <Routes>
        <Route path="/admin/tables/qr" element={<AdminTableQrPage />} />
        <Route path="/login" element={<p>Login screen</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('AdminTableQrPage', () => {
  it('previews an active table QR with accessible download and print controls', async () => {
    const fetchMock = mockFetch()
    const printSpy = vi.fn()
    vi.stubGlobal('print', printSpy)
    renderPage()

    expect(
      await screen.findByRole('heading', { name: 'Table QR codes' }),
    ).toBeTruthy()
    expect(screen.getByRole('link', { name: 'Back to admin' }).getAttribute('href')).toBe(
      '/admin',
    )
    const activeRadio = (await screen.findByRole('radio', {
      name: 'Table 4',
    })) as HTMLInputElement
    expect(activeRadio.checked).toBe(true)
    expect(
      (screen.getByRole('radio', { name: 'Table 12 (inactive)' }) as HTMLInputElement)
        .checked,
    ).toBe(false)

    expect(
      await screen.findByRole('img', { name: 'QR code for table 4' }),
    ).toBeTruthy()
    expect(screen.getByText('https://app.example/t/token-4')).toBeTruthy()

    const svgLink = screen.getByRole('link', {
      name: 'Download SVG QR code for table 4',
    })
    expect(svgLink.getAttribute('href')).toBe(
      '/api/admin/tables/t-4/qr?format=svg&download=1',
    )
    expect(svgLink.hasAttribute('download')).toBe(true)
    const pngLink = screen.getByRole('link', {
      name: 'Download PNG QR code for table 4',
    })
    expect(pngLink.getAttribute('href')).toBe(
      '/api/admin/tables/t-4/qr?format=png&download=1',
    )
    expect(pngLink.hasAttribute('download')).toBe(true)

    const printButton = screen.getByRole('button', {
      name: 'Print card for table 4',
    })
    fireEvent.click(printButton)
    expect(printSpy).toHaveBeenCalledTimes(1)
    expect(fetchMock).toHaveBeenCalledWith('/api/admin/tables')
    expect(fetchMock).toHaveBeenCalledWith('/api/admin/tables/t-4/qr')
  })

  it('explains that an inactive table cannot generate a QR code', async () => {
    const fetchMock = mockFetch()
    renderPage()

    const inactiveRadio = await screen.findByRole('radio', {
      name: 'Table 12 (inactive)',
    })
    fireEvent.click(inactiveRadio)

    expect(
      await screen.findByText(
        'Table 12 is inactive — reactivate it to generate a QR code.',
      ),
    ).toBeTruthy()
    expect(screen.queryByRole('img', { name: 'QR code for table 12' })).toBeNull()
    expect(
      screen.queryByRole('link', { name: /Download .* QR code for table 12/ }),
    ).toBeNull()
    expect(
      screen.queryByRole('button', { name: /Print card for table 12/ }),
    ).toBeNull()
    expect(fetchMock).not.toHaveBeenCalledWith('/api/admin/tables/t-12/qr')
  })

  it('retries a failed QR request and redirects to login on 401', async () => {
    let qrAttempts = 0
    const fetchMock = vi.fn(async (url: string) => {
      if (url === '/api/admin/tables') {
        return { ok: true, status: 200, json: async () => ({ tables: TABLES }) }
      }
      if (url === '/api/admin/tables/t-4/qr') {
        qrAttempts += 1
        if (qrAttempts === 1) {
          return { ok: false, status: 503, json: async () => ({}) }
        }
        return { ok: false, status: 401, json: async () => ({}) }
      }
      throw new Error(`Unexpected fetch ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()

    expect(await screen.findByRole('alert')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }))

    await waitFor(() => {
      expect(screen.getByText('Login screen')).toBeTruthy()
    })
    expect(fetchMock).toHaveBeenCalledTimes(3)
  })

  it('bulk-creates sequential labels, keeps the list current, and prevents double submits', async () => {
    const postBodies: Record<string, unknown>[] = []
    const created = new Map<string, (typeof TABLES)[number]>()
    let postCalls = 0
    let releaseFirst: () => void = () => {}
    const firstGate = new Promise<void>((resolve) => {
      releaseFirst = resolve
    })
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (url === '/api/admin/tables' && method === 'GET') {
        return { ok: true, status: 200, json: async () => ({ tables: [] }) }
      }
      if (url === '/api/admin/tables' && method === 'POST') {
        postCalls += 1
        const body = JSON.parse(String(init?.body)) as { label: string }
        postBodies.push(body)
        if (postCalls === 1) await firstGate
        const table = {
          id: `t-${body.label}`,
          label: body.label,
          qr_token: `token-${body.label}`,
          is_active: true,
          created_at: '2026-12-29T12:00:00Z',
          updated_at: '2026-12-29T12:00:00Z',
        }
        created.set(table.id, table)
        return { ok: true, status: 201, json: async () => ({ table }) }
      }
      const qrMatch = /^\/api\/admin\/tables\/([^/]+)\/qr$/.exec(url)
      if (qrMatch) {
        const table = created.get(decodeURIComponent(qrMatch[1]))
        if (!table) throw new Error(`Unexpected fetch ${url}`)
        return {
          ok: true,
          status: 200,
          json: async () => ({
            table: { id: table.id, label: table.label, is_active: true },
            url: `https://app.example/t/${table.qr_token}`,
            svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>',
          }),
        }
      }
      throw new Error(`Unexpected fetch ${method} ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()

    await screen.findByText('No tables yet. Add your first table to generate a QR code.')
    fireEvent.change(screen.getByLabelText('Starting number'), {
      target: { value: '5' },
    })
    fireEvent.change(screen.getByLabelText('Number of tables'), {
      target: { value: '3' },
    })
    const createButton = screen.getByRole('button', {
      name: 'Create tables',
    }) as HTMLButtonElement
    fireEvent.click(createButton)
    await waitFor(() => expect(postCalls).toBe(1))
    expect(createButton.disabled).toBe(true)
    fireEvent.click(createButton)
    expect(postCalls).toBe(1)

    releaseFirst()
    expect(await screen.findByText('Created 3 tables.')).toBeTruthy()
    expect(postBodies).toEqual([{ label: '5' }, { label: '6' }, { label: '7' }])
    expect(screen.getByRole('radio', { name: 'Table 5' })).toBeTruthy()
    expect(screen.getByRole('radio', { name: 'Table 6' })).toBeTruthy()
    expect(
      (screen.getByRole('radio', { name: 'Table 7' }) as HTMLInputElement).checked,
    ).toBe(true)
    expect(createButton.disabled).toBe(false)
  })

  it('validates bulk bounds and stops on the first duplicate while keeping created tables', async () => {
    const postBodies: Record<string, unknown>[] = []
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input)
      const method = init?.method ?? 'GET'
      if (url === '/api/admin/tables' && method === 'GET') {
        return { ok: true, status: 200, json: async () => ({ tables: [] }) }
      }
      if (url === '/api/admin/tables' && method === 'POST') {
        const body = JSON.parse(String(init?.body)) as { label: string }
        postBodies.push(body)
        if (body.label === '2') {
          return {
            ok: false,
            status: 409,
            json: async () => ({ detail: 'Table label already exists' }),
          }
        }
        return {
          ok: true,
          status: 201,
          json: async () => ({
            table: {
              id: `t-${body.label}`,
              label: body.label,
              qr_token: `token-${body.label}`,
              is_active: true,
              created_at: '2026-12-29T12:00:00Z',
              updated_at: '2026-12-29T12:00:00Z',
            },
          }),
        }
      }
      if (url === '/api/admin/tables/t-1/qr') {
        return {
          ok: true,
          status: 200,
          json: async () => ({
            table: { id: 't-1', label: '1', is_active: true },
            url: 'https://app.example/t/token-1',
            svg: '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1 1"/>',
          }),
        }
      }
      throw new Error(`Unexpected fetch ${method} ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()

    await screen.findByText('No tables yet. Add your first table to generate a QR code.')
    fireEvent.change(screen.getByLabelText('Number of tables'), {
      target: { value: '0' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create tables' }))
    expect(screen.getByRole('alert').textContent).toBe(
      'Table count must be a whole number between 1 and 50.',
    )
    fireEvent.change(screen.getByLabelText('Number of tables'), {
      target: { value: '51' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create tables' }))
    expect(screen.getByRole('alert').textContent).toBe(
      'Table count must be a whole number between 1 and 50.',
    )
    fireEvent.change(screen.getByLabelText('Starting number'), {
      target: { value: '0' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create tables' }))
    expect(screen.getByRole('alert').textContent).toBe(
      'Starting number must be a whole number of at least 1.',
    )
    fireEvent.change(screen.getByLabelText('Starting number'), {
      target: { value: '9007199254740991' },
    })
    fireEvent.change(screen.getByLabelText('Number of tables'), {
      target: { value: '3' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create tables' }))
    expect(screen.getByRole('alert').textContent).toBe(
      'Starting number is too large for the selected table count.',
    )
    expect(postBodies).toHaveLength(0)

    fireEvent.change(screen.getByLabelText('Starting number'), {
      target: { value: '1' },
    })
    fireEvent.change(screen.getByLabelText('Number of tables'), {
      target: { value: '4' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create tables' }))

    expect(
      await screen.findByText(
        'Created 1 table, then stopped at Table 2: Table label already exists',
      ),
    ).toBeTruthy()
    expect(postBodies).toEqual([{ label: '1' }, { label: '2' }])
    expect(screen.getByRole('radio', { name: 'Table 1' })).toBeTruthy()
    expect(screen.queryByRole('radio', { name: 'Table 3' })).toBeNull()
  })

  it('prints QR cards for every active table and skips failures', async () => {
    const tables = [
      TABLES[0],
      {
        ...TABLES[0],
        id: 't-5',
        label: '5',
        qr_token: 'token-5',
      },
      TABLES[1],
    ]
    const printSpy = vi.fn()
    vi.stubGlobal('print', printSpy)
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input)
      if (url === '/api/admin/tables') {
        return { ok: true, status: 200, json: async () => ({ tables }) }
      }
      if (url === '/api/admin/tables/t-4/qr') {
        return { ok: true, status: 200, json: async () => qrPayload() }
      }
      if (url === '/api/admin/tables/t-5/qr') {
        return { ok: false, status: 503, json: async () => ({}) }
      }
      throw new Error(`Unexpected fetch ${url}`)
    })
    vi.stubGlobal('fetch', fetchMock)
    renderPage()

    await screen.findByRole('img', { name: 'QR code for table 4' })
    fireEvent.click(screen.getByRole('button', { name: 'Print all QR cards' }))

    const sheet = await screen.findByRole('region', {
      name: 'Print all table QR cards',
    })
    expect(within(sheet).getByText('Table 4')).toBeTruthy()
    expect(within(sheet).getByText('https://app.example/t/token-4')).toBeTruthy()
    expect(
      within(sheet).getByRole('img', { name: 'QR code for table 4' }),
    ).toBeTruthy()
    expect(within(sheet).queryByText('Table 5')).toBeNull()
    expect(within(sheet).queryByText('Table 12')).toBeNull()
    expect(screen.getByText('Skipped QR codes for Table 5.')).toBeTruthy()
    expect(fetchMock).not.toHaveBeenCalledWith('/api/admin/tables/t-12/qr')
    await waitFor(() => expect(printSpy).toHaveBeenCalledTimes(1))
  })

  it('handles print-all loading, failure, and empty states without printing', async () => {
    const printSpy = vi.fn()
    vi.stubGlobal('print', printSpy)
    let qrCalls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url === '/api/admin/tables') {
          return { ok: true, status: 200, json: async () => ({ tables: [TABLES[0]] }) }
        }
        if (url === '/api/admin/tables/t-4/qr') {
          qrCalls += 1
          if (qrCalls === 1) {
            return { ok: true, status: 200, json: async () => qrPayload() }
          }
          return { ok: false, status: 503, json: async () => ({}) }
        }
        throw new Error(`Unexpected fetch ${url}`)
      }),
    )
    const { unmount } = renderPage()
    await screen.findByRole('img', { name: 'QR code for table 4' })
    fireEvent.click(screen.getByRole('button', { name: 'Print all QR cards' }))
    expect(screen.getByText('Loading QR codes for all tables…')).toBeTruthy()
    expect(
      await screen.findByText('Could not load QR codes for any active tables.'),
    ).toBeTruthy()
    expect(
      screen.queryByRole('region', { name: 'Print all table QR cards' }),
    ).toBeNull()
    expect(printSpy).not.toHaveBeenCalled()
    unmount()

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url === '/api/admin/tables') {
          return { ok: true, status: 200, json: async () => ({ tables: [TABLES[1]] }) }
        }
        throw new Error(`Unexpected fetch ${url}`)
      }),
    )
    renderPage()
    await screen.findByRole('radio', { name: 'Table 12 (inactive)' })
    fireEvent.click(screen.getByRole('button', { name: 'Print all QR cards' }))
    expect(await screen.findByText('No active tables to print.')).toBeTruthy()
    expect(printSpy).not.toHaveBeenCalled()
  })

  it('ignores an in-flight print-all after the table list changes', async () => {
    const printSpy = vi.fn()
    vi.stubGlobal('print', printSpy)
    vi.stubGlobal('confirm', vi.fn(() => true))
    let qrCalls = 0
    let gateReleased = false
    let releasePrintAll: () => void = () => {}
    const printAllGate = new Promise<void>((resolve) => {
      releasePrintAll = resolve
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input)
        const method = init?.method ?? 'GET'
        if (url === '/api/admin/tables' && method === 'GET') {
          return { ok: true, status: 200, json: async () => ({ tables: [TABLES[0]] }) }
        }
        if (url === '/api/admin/tables/t-4/qr') {
          qrCalls += 1
          if (qrCalls === 2) {
            await printAllGate
            gateReleased = true
          }
          return { ok: true, status: 200, json: async () => qrPayload() }
        }
        if (url === '/api/admin/tables/t-4' && method === 'DELETE') {
          return { ok: true, status: 204, json: async () => ({}) }
        }
        throw new Error(`Unexpected fetch ${method} ${url}`)
      }),
    )
    renderPage()
    await screen.findByRole('img', { name: 'QR code for table 4' })
    fireEvent.click(screen.getByRole('button', { name: 'Print all QR cards' }))
    expect(screen.getByText('Loading QR codes for all tables…')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Deactivate Table 4' }))
    expect(await screen.findByText('Table deactivated.')).toBeTruthy()
    expect(screen.queryByText('Loading QR codes for all tables…')).toBeNull()

    releasePrintAll()
    await waitFor(() => expect(gateReleased).toBe(true))
    await new Promise((resolve) => setTimeout(resolve, 0))
    expect(qrCalls).toBe(2)
    expect(
      screen.queryByRole('region', { name: 'Print all table QR cards' }),
    ).toBeNull()
    expect(
      document.querySelector('.admin-table-qr')?.classList.contains('printing-all-qr'),
    ).toBe(false)
    expect(printSpy).not.toHaveBeenCalled()
  })

  it('prints a single card after the print-all sheet was loaded', async () => {
    mockFetch()
    const printStates: Array<{ sheet: boolean; printingAll: boolean }> = []
    const printSpy = vi.fn(() => {
      printStates.push({
        sheet: document.querySelector('.print-all-sheet') !== null,
        printingAll:
          document
            .querySelector('.admin-table-qr')
            ?.classList.contains('printing-all-qr') ?? false,
      })
    })
    vi.stubGlobal('print', printSpy)
    renderPage()
    await screen.findByRole('img', { name: 'QR code for table 4' })
    fireEvent.click(screen.getByRole('button', { name: 'Print all QR cards' }))
    await screen.findByRole('region', { name: 'Print all table QR cards' })
    await waitFor(() => expect(printSpy).toHaveBeenCalledTimes(1))
    expect(printStates[0]).toEqual({ sheet: true, printingAll: true })

    fireEvent.click(screen.getByRole('button', { name: 'Print card for table 4' }))
    expect(printSpy).toHaveBeenCalledTimes(2)
    expect(printStates[1]).toEqual({ sheet: false, printingAll: false })
    expect(
      screen.queryByRole('region', { name: 'Print all table QR cards' }),
    ).toBeNull()
  })
})
