import { fireEvent, render, screen, waitFor } from '@testing-library/react'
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
})
