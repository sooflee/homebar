import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import LandingPage from '../pages/LandingPage'

const SERVICE_MESSAGE = "We can't reach the bar service right now. Try again in a moment."

function renderLanding() {
  return render(
    <MemoryRouter>
      <LandingPage />
    </MemoryRouter>,
  )
}

describe('LandingPage', () => {
  it('renders Homebar heading, bar-code form, and no technical health status when healthy', async () => {
    const json = vi.fn().mockResolvedValue({ status: 'ok', database: true })
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json,
    })
    vi.stubGlobal('fetch', mockFetch)

    renderLanding()

    expect(screen.getByRole('heading', { level: 1, name: 'Homebar' })).toBeTruthy()
    expect(screen.getByLabelText('Bar code')).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Open menu' })).toBeTruthy()
    expect(screen.queryByText('Checking API…')).toBeNull()
    expect(screen.queryByText('API and database are reachable.')).toBeNull()
    expect(mockFetch).toHaveBeenCalledWith('/api/health')

    await vi.waitFor(() => expect(json).toHaveBeenCalled())
    expect(screen.queryByText('Checking API…')).toBeNull()
    expect(screen.queryByText('API and database are reachable.')).toBeNull()
    expect(screen.queryByRole('status')).toBeNull()
  })

  it('shows plain-language service message when fetch fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))

    renderLanding()

    const status = await screen.findByRole('status')
    expect(status.textContent).toBe(SERVICE_MESSAGE)
  })

  it('shows plain-language service message when health responds non-ok', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: false,
        status: 503,
        json: async () => ({}),
      }),
    )

    renderLanding()

    const status = await screen.findByRole('status')
    expect(status.textContent).toBe(SERVICE_MESSAGE)
  })
})
