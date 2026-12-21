import { describe, expect, it, vi } from 'vitest'
import { trackFunnelEvent } from '../funnelAnalytics'

function fetchBody(mockFetch: ReturnType<typeof vi.fn>, callIndex = 0): Record<string, unknown> {
  const options = mockFetch.mock.calls[callIndex][1] as RequestInit
  return JSON.parse(options.body as string) as Record<string, unknown>
}

describe('funnelAnalytics', () => {
  it('trackFunnelEvent posts allowlisted event without guest token', () => {
    localStorage.setItem('homebar_guest_token', 'storage-secret')
    const getItem = vi.spyOn(Storage.prototype, 'getItem')
    const mockFetch = vi.fn().mockResolvedValue({ ok: true, status: 202 })
    vi.stubGlobal('fetch', mockFetch)

    trackFunnelEvent('menu_viewed', '  demo-bar  ')

    expect(mockFetch).toHaveBeenCalledTimes(1)
    const [url, options] = mockFetch.mock.calls[0] as [string, RequestInit]
    expect(url).toBe('/api/bars/funnel-events')
    expect(options.method).toBe('POST')
    expect(options.keepalive).toBe(true)
    expect(getItem).not.toHaveBeenCalled()

    const body = fetchBody(mockFetch)
    expect(body).toEqual({ event: 'menu_viewed', bar_slug: 'demo-bar' })
    expect(Object.keys(body).sort()).toEqual(['bar_slug', 'event'])
    expect(JSON.stringify(body)).not.toContain('storage-secret')
    expect(JSON.stringify(body)).not.toContain('guest_token')

    getItem.mockRestore()
  })

  it('trackFunnelEvent omits blank slug and truncates long slugs', () => {
    const mockFetch = vi.fn().mockResolvedValue({ ok: true, status: 202 })
    vi.stubGlobal('fetch', mockFetch)

    trackFunnelEvent('orders_viewed')
    trackFunnelEvent('cart_opened', '   ')
    trackFunnelEvent('order_placed', 's'.repeat(150))

    expect(fetchBody(mockFetch, 0)).toEqual({ event: 'orders_viewed' })
    expect(fetchBody(mockFetch, 1)).toEqual({ event: 'cart_opened' })
    const truncated = fetchBody(mockFetch, 2)
    expect(truncated.event).toBe('order_placed')
    expect(truncated.bar_slug).toBe('s'.repeat(100))
  })

  it('trackFunnelEvent swallows failures', async () => {
    const rejected = vi.fn().mockRejectedValue(new Error('analytics down'))
    vi.stubGlobal('fetch', rejected)

    expect(() => trackFunnelEvent('menu_viewed', 'demo-bar')).not.toThrow()
    await Promise.resolve()
    await Promise.resolve()
    expect(rejected).toHaveBeenCalledTimes(1)

    const throwing = vi.fn(() => {
      throw new Error('sync failure')
    })
    vi.stubGlobal('fetch', throwing)

    expect(() => trackFunnelEvent('order_placed', 'demo-bar')).not.toThrow()
    expect(throwing).toHaveBeenCalledTimes(1)
  })
})
