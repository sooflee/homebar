import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import AdminShiftCodesPage from '../pages/AdminShiftCodesPage'

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  }
}

function installFetch() {
  const createdCode = 'ABCD-EFGH-IJKL'
  const mockFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url === '/api/admin/shift-codes' && (init?.method ?? 'GET') === 'GET') {
      return jsonResponse({ shift_codes: [] })
    }
    if (url === '/api/admin/shift-codes' && init?.method === 'POST') {
      return jsonResponse(
        {
          shift_code: {
            id: 'sc-1',
            label: 'Friday night',
            role: 'bartender',
            created_at: '2026-12-23T20:00:00Z',
            expires_at: null,
            revoked_at: null,
          },
          code: createdCode,
        },
        201,
      )
    }
    throw new Error(`Unexpected fetch: ${url}`)
  })
  vi.stubGlobal('fetch', mockFetch)
  return { createdCode }
}

function installClipboard(writeText: (text: string) => Promise<void>) {
  Object.defineProperty(navigator, 'clipboard', {
    value: { writeText },
    configurable: true,
  })
}

function renderPage() {
  return render(
    <MemoryRouter>
      <AdminShiftCodesPage />
    </MemoryRouter>,
  )
}

async function submitCreate() {
  fireEvent.change(screen.getByLabelText('Label'), { target: { value: 'Friday night' } })
  fireEvent.click(screen.getByRole('button', { name: 'Create code' }))
}

describe('AdminShiftCodesPage accessible names', () => {
  it('gives each revoke button a distinct accessible name with the code label', async () => {
    const codes = [
      {
        id: 'sc-friday',
        label: 'Friday night',
        role: 'bartender',
        created_at: '2026-12-21T16:05:00Z',
        expires_at: null,
        revoked_at: null,
      },
      {
        id: 'sc-saturday',
        label: 'Saturday night',
        role: 'server',
        created_at: '2026-12-21T17:05:00Z',
        expires_at: null,
        revoked_at: null,
      },
    ]
    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input)
        if (url === '/api/admin/shift-codes') {
          return jsonResponse({ shift_codes: codes })
        }
        throw new Error(`Unexpected fetch: ${url}`)
      }),
    )

    renderPage()

    const friday = await screen.findByRole('button', {
      name: /^Revoke shift code Friday night created /,
    })
    const saturday = screen.getByRole('button', {
      name: /^Revoke shift code Saturday night created /,
    })

    expect(friday.textContent).toBe('Revoke')
    expect(saturday.textContent).toBe('Revoke')
    const labels = [friday, saturday].map((button) => button.getAttribute('aria-label'))
    expect(new Set(labels).size).toBe(2)
  })
})

describe('AdminShiftCodesPage announcements', () => {
  it('announces a created shift code with a heading, live status, and focus', async () => {
    const { createdCode } = installFetch()
    renderPage()
    await screen.findByText('No shift codes yet.')

    await submitCreate()

    const heading = await screen.findByRole('heading', { name: 'New shift code', level: 2 })
    const panel = screen.getByRole('region', { name: 'New shift code' })
    expect(panel.getAttribute('aria-labelledby')).toBe(heading.id)

    const live = within(panel).getByRole('status')
    expect(live.getAttribute('aria-live')).toBe('polite')
    expect(live.getAttribute('aria-atomic')).toBe('true')
    expect(live.contains(within(panel).getByText(createdCode))).toBe(true)
    expect(live.textContent).toContain('This code will not be shown again.')

    await waitFor(() => {
      expect(document.activeElement).toBe(heading)
    })
  })

  it('announces copy success and failure in a status message', async () => {
    installFetch()
    const writeText = vi.fn(async () => undefined)
    installClipboard(writeText)
    renderPage()
    await screen.findByText('No shift codes yet.')

    await submitCreate()
    const panel = await screen.findByRole('region', { name: 'New shift code' })

    fireEvent.click(within(panel).getByRole('button', { name: 'Copy code' }))
    expect(await within(panel).findByText('Code copied to clipboard.')).toBeTruthy()
    expect(within(panel).getByText('Code copied to clipboard.').getAttribute('role')).toBe(
      'status',
    )
    expect(within(panel).getByRole('button', { name: 'Copied' })).toBeTruthy()
    expect(writeText).toHaveBeenCalledWith('ABCD-EFGH-IJKL')

    writeText.mockRejectedValueOnce(new Error('denied'))
    fireEvent.click(within(panel).getByRole('button', { name: 'Copied' }))
    expect(
      await within(panel).findByText('Could not copy code. Copy it manually.'),
    ).toBeTruthy()
    expect(within(panel).getByRole('button', { name: 'Copy failed' })).toBeTruthy()
  })
})
