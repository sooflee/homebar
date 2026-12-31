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

function installFetch(
  shiftCodeOverrides: Partial<{
    label: string
    role: string
    expires_at: string | null
  }> = {},
) {
  const createdCode = 'ABCD-EFGH-IJKL'
  const postBodies: Record<string, unknown>[] = []
  const mockFetch = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    if (url === '/api/admin/shift-codes' && (init?.method ?? 'GET') === 'GET') {
      return jsonResponse({ shift_codes: [] })
    }
    if (url === '/api/admin/shift-codes' && init?.method === 'POST') {
      postBodies.push(JSON.parse(String(init.body)) as Record<string, unknown>)
      return jsonResponse(
        {
          shift_code: {
            id: 'sc-1',
            label: 'Friday night',
            role: 'bartender',
            created_at: '2026-12-23T20:00:00Z',
            expires_at: null,
            revoked_at: null,
            ...shiftCodeOverrides,
          },
          code: createdCode,
        },
        201,
      )
    }
    throw new Error(`Unexpected fetch: ${url}`)
  })
  vi.stubGlobal('fetch', mockFetch)
  return { createdCode, postBodies }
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

const nodeEnv = (
  globalThis as unknown as { process: { env: Record<string, string | undefined> } }
).process.env

function setTimezone(timezone: string): () => void {
  const previous = nodeEnv.TZ
  nodeEnv.TZ = timezone
  return () => {
    if (previous === undefined) {
      delete nodeEnv.TZ
    } else {
      nodeEnv.TZ = previous
    }
  }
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

  it('shows the created code label, role, and expiry inside the live status receipt', async () => {
    installFetch()
    renderPage()
    await screen.findByText('No shift codes yet.')

    await submitCreate()

    const panel = await screen.findByRole('region', { name: 'New shift code' })
    const live = within(panel).getByRole('status')
    expect(live.textContent).toContain('Friday night')
    expect(live.textContent).toContain('Bartender')
    expect(live.textContent).toContain('Expires Never')
    const meta = live.querySelector('.created-meta')
    expect(meta).not.toBeNull()
    expect(live.contains(meta)).toBe(true)
    expect(meta?.textContent).toContain('Friday night')
  })

  it('shows Unlabeled and the formatted expiry when the created code has one', async () => {
    installFetch({ label: '', role: 'server', expires_at: '2026-12-23T20:00:00Z' })
    renderPage()
    await screen.findByText('No shift codes yet.')

    fireEvent.click(screen.getByRole('button', { name: 'Create code' }))

    const panel = await screen.findByRole('region', { name: 'New shift code' })
    const live = within(panel).getByRole('status')
    expect(live.textContent).toContain('Unlabeled')
    expect(live.textContent).toContain('Server')
    expect(live.textContent).not.toContain('Expires Never')
    const time = live.querySelector('time')
    expect(time).not.toBeNull()
    expect(time?.getAttribute('datetime')).toBe('2026-12-23T20:00:00Z')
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

describe('AdminShiftCodesPage expiry input', () => {
  it('renders the optional expiry field as a text input with an explicit placeholder and helper text', async () => {
    installFetch()
    renderPage()
    await screen.findByText('No shift codes yet.')

    const input = screen.getByLabelText('Expires at (optional)') as HTMLInputElement
    expect(input.type).toBe('text')
    expect(input.placeholder).toBe('YYYY-MM-DD HH:MM')
    expect(input.value).toBe('')
    expect(input.getAttribute('autocomplete')).toBe('off')
    const helper = screen.getByText(
      'Leave blank for no expiry. Use YYYY-MM-DD HH:MM in your local time.',
    )
    expect(input.getAttribute('aria-describedby')).toBe(helper.id)
    expect(
      document.querySelectorAll('input[type="date"], input[type="datetime-local"]'),
    ).toHaveLength(0)
  })

  it('omits expires_at when the expiry field is blank', async () => {
    const { postBodies } = installFetch()
    renderPage()
    await screen.findByText('No shift codes yet.')

    await submitCreate()

    await waitFor(() => {
      expect(postBodies).toHaveLength(1)
    })
    expect(postBodies[0]).toEqual({ label: 'Friday night', role: 'bartender' })
  })

  it('converts typed local YYYY-MM-DD HH:MM expiry to a UTC timestamp', async () => {
    const restoreTz = setTimezone('America/Los_Angeles')
    try {
      const { postBodies } = installFetch()
      renderPage()
      await screen.findByText('No shift codes yet.')

      fireEvent.change(screen.getByLabelText('Label'), { target: { value: 'Friday night' } })
      fireEvent.change(screen.getByLabelText('Expires at (optional)'), {
        target: { value: '2027-01-02 03:04' },
      })
      fireEvent.click(screen.getByRole('button', { name: 'Create code' }))

      await waitFor(() => {
        expect(postBodies).toHaveLength(1)
      })
      expect(postBodies[0]).toEqual({
        label: 'Friday night',
        role: 'bartender',
        expires_at: '2027-01-02T11:04:00Z',
      })
      await screen.findByRole('region', { name: 'New shift code' })

      fireEvent.change(screen.getByLabelText('Label'), { target: { value: 'ISO style' } })
      fireEvent.change(screen.getByLabelText('Expires at (optional)'), {
        target: { value: '2027-01-02T03:04' },
      })
      fireEvent.click(screen.getByRole('button', { name: 'Create code' }))

      await waitFor(() => {
        expect(postBodies).toHaveLength(2)
      })
      expect(postBodies[1]).toEqual({
        label: 'ISO style',
        role: 'bartender',
        expires_at: '2027-01-02T11:04:00Z',
      })
    } finally {
      restoreTz()
    }
  })

  it('rejects malformed expiry text client-side without posting', async () => {
    const { postBodies } = installFetch()
    renderPage()
    await screen.findByText('No shift codes yet.')

    for (const bad of ['2027-02-30 10:00', '2027-01-02 25:00', 'tomorrow']) {
      fireEvent.change(screen.getByLabelText('Label'), { target: { value: 'Bad expiry' } })
      fireEvent.change(screen.getByLabelText('Expires at (optional)'), {
        target: { value: bad },
      })
      fireEvent.click(screen.getByRole('button', { name: 'Create code' }))

      const alert = await screen.findByRole('alert')
      expect(alert.textContent).toBe('Expires at must use YYYY-MM-DD HH:MM format.')
      expect(postBodies).toHaveLength(0)
      expect(screen.queryByRole('region', { name: 'New shift code' })).toBeNull()
    }
  })
})
