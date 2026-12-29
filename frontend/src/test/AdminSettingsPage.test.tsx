import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import AdminSettingsPage from '../pages/AdminSettingsPage'

function barPayload() {
  return {
    id: 'b1',
    slug: 'demo-bar',
    name: 'The Home Bar',
    tagline: '',
    currency: 'USD',
    payments_enabled: false,
  }
}

function mockFetch(initial = barPayload()) {
  const fetchMock = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === '/api/admin/bar' && init?.method === 'PATCH') {
      const body = JSON.parse(init.body as string) as {
        name: string
        tagline: string
        slug: string
        currency: string
      }
      return {
        ok: true,
        status: 200,
        json: async () => ({
          ...initial,
          slug: body.slug,
          name: body.name,
          tagline: body.tagline,
          currency: body.currency,
        }),
      }
    }
    return { ok: true, status: 200, json: async () => initial }
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/admin/settings']}>
      <AdminSettingsPage />
    </MemoryRouter>,
  )
}

describe('AdminSettingsPage slug help and change warning', () => {
  it('explains the guest-link and QR impact and has no warning at the saved slug', async () => {
    mockFetch()
    renderPage()

    const slugInput = await screen.findByLabelText('Slug')
    expect(slugInput.getAttribute('aria-describedby')).toBe('settings-slug-hint')
    const hint = document.getElementById('settings-slug-hint')
    expect(hint?.textContent).toContain('guest link and QR code')
    expect(hint?.textContent).toContain('breaks links already shared')
    expect(document.getElementById('settings-slug-change')).toBeNull()
  })

  it('previews the guest-link change and warns when the slug is edited', async () => {
    mockFetch()
    renderPage()

    const slugInput = await screen.findByLabelText('Slug')
    fireEvent.change(slugInput, { target: { value: 'new-bar' } })

    const warning = document.getElementById('settings-slug-change')
    expect(warning?.getAttribute('aria-live')).toBe('polite')
    expect(warning?.textContent).toContain('/b/demo-bar')
    expect(warning?.textContent).toContain('/b/new-bar')
    expect(warning?.textContent).toContain('already shared will stop working')

    fireEvent.change(slugInput, { target: { value: 'demo-bar' } })
    expect(document.getElementById('settings-slug-change')).toBeNull()
  })

  it('shows the empty-slug warning when the slug is cleared', async () => {
    mockFetch()
    renderPage()

    const slugInput = await screen.findByLabelText('Slug')
    fireEvent.change(slugInput, { target: { value: '   ' } })

    const warning = document.getElementById('settings-slug-change')
    expect(warning?.textContent).toBe(
      'Enter a slug; links and QR codes already shared will stop working if the slug changes.',
    )
  })

  it('hides the change warning and updates the guest link after saving a new slug', async () => {
    mockFetch()
    renderPage()

    const slugInput = await screen.findByLabelText('Slug')
    fireEvent.change(slugInput, { target: { value: 'party-bar' } })
    expect(document.getElementById('settings-slug-change')).not.toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Save settings' }))

    await waitFor(() => {
      expect(screen.getByRole('status').textContent).toBe('Settings saved.')
    })
    expect(document.getElementById('settings-slug-change')).toBeNull()
    expect(screen.getByText('/b/party-bar')).toBeTruthy()
  })

  it('sends a trimmed slug in the PATCH body and shows the trimmed guest link', async () => {
    const fetchMock = mockFetch()
    renderPage()

    const slugInput = await screen.findByLabelText('Slug')
    fireEvent.change(slugInput, { target: { value: '  party-bar  ' } })
    const warning = document.getElementById('settings-slug-change')
    expect(warning?.textContent).toContain('/b/party-bar.')

    fireEvent.click(screen.getByRole('button', { name: 'Save settings' }))

    await waitFor(() => {
      expect(screen.getByRole('status').textContent).toBe('Settings saved.')
    })
    const patchCall = fetchMock.mock.calls.find(
      ([url, init]) => url === '/api/admin/bar' && (init as RequestInit | undefined)?.method === 'PATCH',
    )
    if (!patchCall) throw new Error('Expected a PATCH request')
    const body = JSON.parse((patchCall[1] as RequestInit).body as string) as { slug: string }
    expect(body.slug).toBe('party-bar')
    expect((slugInput as HTMLInputElement).value).toBe('party-bar')
    expect(screen.getByText('/b/party-bar')).toBeTruthy()
  })
})

describe('AdminSettingsPage currency exponent warnings', () => {
  it('warns when a currency edit crosses exponent groups and links to payments', async () => {
    mockFetch()
    renderPage()

    const currencyInput = await screen.findByLabelText('Currency')
    fireEvent.change(currencyInput, { target: { value: 'jpy' } })

    const warning = document.getElementById('settings-currency-change')
    expect(warning?.getAttribute('aria-live')).toBe('polite')
    expect(warning?.textContent).toContain(
      'USD to JPY changes the number of decimal places used for prices',
    )
    expect(warning?.textContent).toContain('re-enter all menu prices')
    expect(warning?.textContent).not.toContain('exponent groups')
    expect(warning?.querySelector('a')?.getAttribute('href')).toBe('/admin/payments')

    fireEvent.change(currencyInput, { target: { value: 'EUR' } })
    expect(document.getElementById('settings-currency-change')).toBeNull()
  })

  it('warns when the edited currency is unsupported', async () => {
    mockFetch()
    renderPage()

    const currencyInput = await screen.findByLabelText('Currency')
    fireEvent.change(currencyInput, { target: { value: 'CHF' } })

    expect(screen.getByText(/CHF is not supported for payments/)).toBeTruthy()
    expect(document.getElementById('settings-currency-change')).toBeNull()
  })
})
