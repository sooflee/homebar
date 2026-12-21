import { afterEach, describe, expect, it, vi } from 'vitest'
import { APP_RELEASE, installGlobalErrorHandlers, reportClientError } from '../errorReporting'

afterEach(() => {
  window.history.replaceState({}, '', '/')
})

function fetchBody(mockFetch: ReturnType<typeof vi.fn>, callIndex = 0): Record<string, unknown> {
  const options = mockFetch.mock.calls[callIndex][1] as RequestInit
  return JSON.parse(options.body as string) as Record<string, unknown>
}

describe('errorReporting', () => {
  it('reportClientError sends bounded bar-scoped payload without guest_token', async () => {
    window.history.replaceState({}, '', '/b/demo-bar')
    localStorage.setItem('homebar_guest_token', 'storage-secret')
    const getItem = vi.spyOn(Storage.prototype, 'getItem')
    const mockFetch = vi.fn().mockResolvedValue({ ok: true, status: 202 })
    vi.stubGlobal('fetch', mockFetch)

    reportClientError(
      new Error('m'.repeat(600)),
      `/b/demo-bar?guest_token=query-secret#frag`,
    )

    expect(mockFetch).toHaveBeenCalledTimes(1)
    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/bars/client-errors')
    expect(options.method).toBe('POST')
    expect(options.keepalive).toBe(true)
    expect(getItem).not.toHaveBeenCalled()

    const body = fetchBody(mockFetch)
    expect(body.route).toBe('/b/demo-bar')
    expect(body.error_name).toBe('Error')
    expect(body.error_message).toBe('m'.repeat(500))
    expect(body.release).toBe(APP_RELEASE)
    expect(body.bar_slug).toBe('demo-bar')
    expect('guest_token' in body).toBe(false)
    expect(JSON.stringify(body)).not.toContain('storage-secret')
    expect(JSON.stringify(body)).not.toContain('query-secret')

    getItem.mockRestore()
  })

  it('global handlers report error and unhandledrejection events and uninstall cleanly', () => {
    window.history.replaceState({}, '', '/')
    const mockFetch = vi.fn().mockResolvedValue({ ok: true, status: 202 })
    vi.stubGlobal('fetch', mockFetch)

    const uninstall = installGlobalErrorHandlers()

    const errorEvent = new Event('error') as ErrorEvent
    Object.defineProperty(errorEvent, 'error', { value: null })
    Object.defineProperty(errorEvent, 'message', { value: 'global boom' })
    window.dispatchEvent(errorEvent)

    const rejectionEvent = new Event('unhandledrejection') as PromiseRejectionEvent
    Object.defineProperty(rejectionEvent, 'reason', {
      value: new Error('unhandled boom'),
    })
    window.dispatchEvent(rejectionEvent)

    expect(mockFetch).toHaveBeenCalledTimes(2)
    const first = fetchBody(mockFetch, 0)
    const second = fetchBody(mockFetch, 1)
    expect(first).toEqual({
      route: '/',
      error_name: 'Error',
      error_message: 'global boom',
      release: APP_RELEASE,
    })
    expect(second).toEqual({
      route: '/',
      error_name: 'Error',
      error_message: 'unhandled boom',
      release: APP_RELEASE,
    })

    uninstall()
    window.dispatchEvent(errorEvent)
    window.dispatchEvent(rejectionEvent)
    expect(mockFetch).toHaveBeenCalledTimes(2)
  })

  it('reportClientError swallows rejected fetch', async () => {
    const mockFetch = vi.fn().mockRejectedValue(new Error('network down'))
    vi.stubGlobal('fetch', mockFetch)

    expect(() => reportClientError(new Error('boom'))).not.toThrow()
    await Promise.resolve()
    await Promise.resolve()
    expect(mockFetch).toHaveBeenCalledTimes(1)
  })
})
