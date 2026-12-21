import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import LandingPage from '../pages/LandingPage'

function renderLanding() {
  return render(
    <MemoryRouter>
      <LandingPage />
    </MemoryRouter>,
  )
}

describe('LandingPage', () => {
  it('renders Homebar heading and resolves API status', async () => {
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({ status: 'ok', database: true }),
    })
    vi.stubGlobal('fetch', mockFetch)

    renderLanding()

    expect(screen.getByRole('heading', { level: 1, name: 'Homebar' })).toBeTruthy()
    expect(screen.getByText('Checking API…')).toBeTruthy()

    const status = await screen.findByText('API and database are reachable.')
    expect(status.getAttribute('data-state')).toBe('ok')
    expect(mockFetch).toHaveBeenCalledWith('/api/health')
  })

  it('shows API unreachable state when fetch fails', async () => {
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')))

    renderLanding()

    const status = await screen.findByText('API is not reachable yet.')
    expect(status.getAttribute('data-state')).toBe('down')
  })
})
