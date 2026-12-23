import { render, screen } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import ErrorBoundary from '../ErrorBoundary'

afterEach(() => {
  window.history.replaceState({}, '', '/')
})

function Exploding(): never {
  throw new TypeError('boom in render')
}

describe('ErrorBoundary', () => {
  it('renders recovery screen and reports render error', () => {
    window.history.replaceState({}, '', '/b/demo-bar')
    const mockFetch = vi.fn().mockResolvedValue({ ok: true, status: 202 })
    vi.stubGlobal('fetch', mockFetch)
    const getItem = vi.spyOn(Storage.prototype, 'getItem')
    const consoleError = vi.spyOn(console, 'error').mockImplementation(() => {})

    render(
      <ErrorBoundary>
        <Exploding />
      </ErrorBoundary>,
    )

    expect(screen.getByRole('alert')).toBeTruthy()
    expect(document.title).toBe('Something went wrong — Homebar')
    expect(
      screen.getByRole('heading', { level: 1, name: 'Something went wrong' }),
    ).toBeTruthy()
    expect(screen.getByRole('button', { name: 'Reload page' })).toBeTruthy()
    const backLink = screen.getByRole('link', { name: 'Back to menu' }) as HTMLAnchorElement
    expect(backLink.getAttribute('href')).toBe('/')

    expect(mockFetch).toHaveBeenCalledTimes(1)
    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/bars/client-errors')
    const body = JSON.parse(options.body as string) as Record<string, unknown>
    expect(body.route).toBe('/b/demo-bar')
    expect(body.error_name).toBe('TypeError')
    expect(body.error_message).toBe('boom in render')
    expect(typeof body.release).toBe('string')
    expect(body.bar_slug).toBe('demo-bar')
    expect('guest_token' in body).toBe(false)
    expect(getItem).not.toHaveBeenCalled()

    getItem.mockRestore()
    consoleError.mockRestore()
  })
})
