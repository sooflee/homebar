// @vitest-environment node
import fs from 'node:fs'
import path from 'node:path'
import { fileURLToPath } from 'node:url'

import { afterEach, describe, expect, it, vi } from 'vitest'

import { SECURITY_HEADERS, withSecurityHeaders } from '../../functions/_lib/security-headers.js'
import { onRequest as apiProxy } from '../../functions/api/[[path]].js'
import { onRequest as spaFallback } from '../../functions/[[path]].js'

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', '..')

function expectSecurityHeaders(headers: Headers) {
  for (const [name, value] of Object.entries(SECURITY_HEADERS)) {
    expect(headers.get(name)).toBe(value)
  }
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('withSecurityHeaders', () => {
  it('sets all headers and preserves status, body, existing headers, and Set-Cookie', async () => {
    const upstreamHeaders = new Headers({ 'X-Custom': 'kept', 'Content-Type': 'text/plain' })
    upstreamHeaders.append('Set-Cookie', 'a=1; Path=/')
    upstreamHeaders.append('Set-Cookie', 'b=2; Path=/')
    upstreamHeaders.set('Content-Security-Policy', 'old-policy')
    const original = new Response('hello', {
      status: 201,
      statusText: 'Created',
      headers: upstreamHeaders,
    })

    const wrapped = withSecurityHeaders(original)

    expect(wrapped.status).toBe(201)
    expect(wrapped.statusText).toBe('Created')
    expect(await wrapped.text()).toBe('hello')
    expect(wrapped.headers.get('X-Custom')).toBe('kept')
    expect(wrapped.headers.get('Content-Type')).toBe('text/plain')
    expect(wrapped.headers.getSetCookie()).toEqual(['a=1; Path=/', 'b=2; Path=/'])
    expect(wrapped.headers.get('Content-Security-Policy')).toBe(
      SECURITY_HEADERS['Content-Security-Policy'],
    )
    expectSecurityHeaders(wrapped.headers)
  })

  it('can skip CSP while keeping the other headers', () => {
    const wrapped = withSecurityHeaders(new Response('ok'), { skipCsp: true })
    expect(wrapped.headers.get('Content-Security-Policy')).toBeNull()
    expect(wrapped.headers.get('X-Frame-Options')).toBe('DENY')
    expect(wrapped.headers.get('X-Content-Type-Options')).toBe('nosniff')
  })
})

describe('Pages API proxy function', () => {
  it('hardens the proxied response and preserves cookies and body', async () => {
    const upstreamHeaders = new Headers({ 'Set-Cookie': 'session=abc; Path=/; HttpOnly' })
    const fetchMock = vi.fn(async () => new Response('{"ok":true}', { status: 200, headers: upstreamHeaders }))
    vi.stubGlobal('fetch', fetchMock)

    const request = new Request('https://homebar-8d5.pages.dev/api/health?x=1')
    const response = await apiProxy({ request })

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const forwarded = (fetchMock.mock.calls[0] as unknown[])[0] as Request
    expect(forwarded.url).toBe('https://homebar.priceguess.workers.dev/api/health?x=1')
    expect(response.status).toBe(200)
    expect(await response.text()).toBe('{"ok":true}')
    expect(response.headers.get('Set-Cookie')).toBe('session=abc; Path=/; HttpOnly')
    expectSecurityHeaders(response.headers)
  })
})

describe('Pages SPA fallback function', () => {
  it('hardens an existing non-404 static response', async () => {
    const response = await spaFallback({
      request: new Request('https://homebar-8d5.pages.dev/assets/app.js'),
      next: async () => new Response('console.log(1)', { status: 200 }),
      env: { ASSETS: { fetch: vi.fn() } },
    })

    expect(response.status).toBe(200)
    expect(await response.text()).toBe('console.log(1)')
    expectSecurityHeaders(response.headers)
  })

  it('hardens the index.html SPA fallback response', async () => {
    const assetsFetch = vi.fn(
      async () => new Response('<html><body>Homebar</body></html>', {
        status: 200,
        headers: { 'Content-Type': 'text/html' },
      }),
    )
    const response = await spaFallback({
      request: new Request('https://homebar-8d5.pages.dev/admin', {
        headers: { accept: 'text/html' },
      }),
      next: async () => new Response('Not found', { status: 404 }),
      env: { ASSETS: { fetch: assetsFetch } },
    })

    expect(assetsFetch).toHaveBeenCalledTimes(1)
    expect(response.status).toBe(200)
    expect(await response.text()).toContain('Homebar')
    expect(response.headers.get('Content-Type')).toBe('text/html')
    expectSecurityHeaders(response.headers)
  })
})

describe('frontend/public/_headers parity', () => {
  it('declares the same headers as SECURITY_HEADERS under /*', () => {
    const text = fs.readFileSync(path.join(ROOT, 'frontend/public/_headers'), 'utf8')
    const parsed: Record<string, string> = {}
    let block: string | null = null
    for (const line of text.split('\n')) {
      if (!line.trim()) continue
      if (!line.startsWith(' ') && !line.startsWith('\t')) {
        block = line.trim()
        continue
      }
      if (block === '/*') {
        const idx = line.indexOf(':')
        parsed[line.slice(0, idx).trim()] = line.slice(idx + 1).trim()
      }
    }
    expect(parsed).toEqual(SECURITY_HEADERS)
  })
})
