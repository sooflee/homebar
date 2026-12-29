import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import LandingPage from '../pages/LandingPage'

const SERVICE_MESSAGE = "We can't reach the restaurant service right now. Try again in a moment."

function LocationProbe() {
  const location = useLocation()
  return <p data-testid="location">{location.pathname}</p>
}

function renderLanding() {
  return render(
    <MemoryRouter>
      <LandingPage />
    </MemoryRouter>,
  )
}

function renderLandingWithRoutes() {
  return render(
    <MemoryRouter initialEntries={['/']}>
      <Routes>
        <Route path="/" element={<LandingPage />} />
        <Route path="/b/:slug" element={<LocationProbe />} />
        <Route path="/t/:qrToken" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('LandingPage', () => {
  it('renders Opentap heading, bar-link form, and no technical health status when healthy', async () => {
    const json = vi.fn().mockResolvedValue({ status: 'ok', database: true })
    const mockFetch = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json,
    })
    vi.stubGlobal('fetch', mockFetch)

    renderLanding()

    expect(screen.getByRole('heading', { level: 1, name: 'Opentap' })).toBeTruthy()
    expect(screen.getByLabelText('Restaurant link or slug')).toBeTruthy()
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

  it('accepts a pasted guest menu URL and navigates to the bar', () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) }))

    renderLandingWithRoutes()

    fireEvent.change(screen.getByLabelText('Restaurant link or slug'), {
      target: { value: 'http://127.0.0.1:4173/b/demo-bar' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Open menu' }))

    expect(screen.getByTestId('location').textContent).toBe('/b/demo-bar')
  })

  it('normalizes raw slug, /b/ path, URL with trailing slash, and query/hash', () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) }))
    const inputs = [
      'demo-bar',
      ' /b/demo-bar ',
      'b/demo-bar',
      'http://127.0.0.1:4173/b/demo-bar',
      'https://homebar-8d5.pages.dev/b/demo-bar/',
      'https://host/b/demo-bar?x=1',
      '/b/demo-bar#top',
      '/demo-bar',
    ]

    for (const value of inputs) {
      renderLandingWithRoutes()
      fireEvent.change(screen.getByLabelText('Restaurant link or slug'), { target: { value } })
      fireEvent.click(screen.getByRole('button', { name: 'Open menu' }))
      expect(screen.getByTestId('location').textContent).toBe('/b/demo-bar')
      cleanup()
    }

    renderLandingWithRoutes()
    fireEvent.change(screen.getByLabelText('Restaurant link or slug'), {
      target: { value: 'https://' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Open menu' }))
    expect(screen.queryByTestId('location')).toBeNull()
  })

  it('navigates to the table menu for pasted table QR links', () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) }))
    const inputs = [
      'http://127.0.0.1:4173/t/demo-table-token',
      'https://host/t/demo-table-token?x=1',
      '/t/demo-table-token',
      't/demo-table-token',
      ' /t/demo-table-token/ ',
      '/t/demo-table-token#top',
    ]

    for (const value of inputs) {
      renderLandingWithRoutes()
      fireEvent.change(screen.getByLabelText('Restaurant link or slug'), { target: { value } })
      fireEvent.click(screen.getByRole('button', { name: 'Open menu' }))
      expect(screen.getByTestId('location').textContent).toBe('/t/demo-table-token')
      cleanup()
    }

    for (const value of ['/t/', 't/']) {
      renderLandingWithRoutes()
      fireEvent.change(screen.getByLabelText('Restaurant link or slug'), { target: { value } })
      fireEvent.click(screen.getByRole('button', { name: 'Open menu' }))
      expect(screen.queryByTestId('location')).toBeNull()
      cleanup()
    }
  })

  it('does not navigate on whitespace-only input', () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({}) }))

    renderLandingWithRoutes()

    const form = screen.getByRole('button', { name: 'Open menu' }).closest('form')!
    fireEvent.change(screen.getByLabelText('Restaurant link or slug'), { target: { value: '   ' } })
    fireEvent.submit(form)

    expect(screen.queryByTestId('location')).toBeNull()
    expect(screen.getByRole('heading', { level: 1, name: 'Opentap' })).toBeTruthy()
  })
})
