import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import AdminPaymentsPage from '../pages/AdminBillingPage'

type BarPayload = {
  id: string
  slug: string
  name: string
  tagline: string
  currency: string
  payments_enabled: boolean
  price_exponent_mode: string
  payments_configured: boolean
  price_reentry_pending: boolean
  price_reentry_at: string | null
  menu_version: number
  menu_digest: string
}

type ReviewPayload = {
  id: string
  order_id: string | null
  payment_session_id: string | null
  source: string
  reason: string
  detail: string
  resolution_status: string
  created_at: string
  resolved_at: string | null
  [key: string]: unknown
}

function barPayload(overrides: Partial<BarPayload> = {}): BarPayload {
  return {
    id: 'bar-1',
    slug: 'my-bar',
    name: 'My Bar',
    tagline: '',
    currency: 'USD',
    payments_enabled: false,
    price_exponent_mode: 'legacy_100',
    payments_configured: false,
    price_reentry_pending: false,
    price_reentry_at: null,
    menu_version: 1,
    menu_digest: 'digest-1',
    ...overrides,
  }
}

function drinksPayload(drinks: Array<{ id: string; name: string; price_cents: number }>) {
  return { drinks }
}

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  }
}

type Call = { url: string; method: string; body?: string }

function installFetch(
  handler: (
    url: string,
    method: string,
    body?: string,
  ) => ReturnType<typeof jsonResponse> | Promise<ReturnType<typeof jsonResponse>>,
) {
  const calls: Call[] = []
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = String(input)
    const method = (init?.method ?? 'GET').toUpperCase()
    const body = typeof init?.body === 'string' ? init.body : undefined
    calls.push({ url, method, body })
    return handler(url, method, body)
  })
  vi.stubGlobal('fetch', fetchMock)
  return { calls, fetchMock }
}

function renderPage() {
  return render(
    <MemoryRouter initialEntries={['/admin/payments']}>
      <AdminPaymentsPage />
    </MemoryRouter>,
  )
}

function renderWithRoutes() {
  return render(
    <MemoryRouter initialEntries={['/admin/payments']}>
      <Routes>
        <Route path="/admin/payments" element={<AdminPaymentsPage />} />
        <Route path="/login" element={<p>Login screen</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('AdminPaymentsPage payment settings', () => {
  it('shows provider/currency/mode state and surfaces 409 toggle errors', async () => {
    const bar = barPayload()
    const { calls } = installFetch((url, method) => {
      if (url === '/api/admin/bar' && method === 'GET') return jsonResponse(bar)
      if (url === '/api/admin/bar' && method === 'PATCH') {
        return jsonResponse({ detail: 'Payments provider is not configured' }, 409)
      }
      if (url === '/api/staff/menu/drinks') return jsonResponse(drinksPayload([]))
      if (url.startsWith('/api/admin/payment-reviews')) {
        return jsonResponse({ payment_reviews: [] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await screen.findByRole('heading', { name: 'Payment settings' })
    const facts = document.querySelector('.payments-facts')
    expect(facts?.textContent).toContain('Disabled')
    expect(facts?.textContent).toContain('Not configured')
    expect(facts?.textContent).toContain('USD')
    expect(facts?.textContent).toContain('Price display')
    expect(facts?.textContent).toContain('Standard')
    expect(facts?.textContent).toContain('Not needed')
    expect(document.body.textContent).not.toContain('Legacy (/100)')
    expect(document.body.textContent).not.toContain('exponent')
    expect(document.body.textContent).not.toContain('minor unit')
    expect(screen.getByText(/payment provider is not configured/i)).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Enable payments' }))
    expect(await screen.findByRole('alert')).toHaveProperty(
      'textContent',
      'Payments provider is not configured',
    )
    const patch = calls.find((call) => call.method === 'PATCH')
    expect(patch?.url).toBe('/api/admin/bar')
    expect(JSON.parse(patch?.body ?? '{}')).toEqual({ payments_enabled: true })
  })

  it('describes price display and re-entry in plain language for a USD bar', async () => {
    const bar = barPayload()
    installFetch((url, method) => {
      if (url === '/api/admin/bar' && method === 'GET') return jsonResponse(bar)
      if (url === '/api/staff/menu/drinks') return jsonResponse(drinksPayload([]))
      if (url.startsWith('/api/admin/payment-reviews')) {
        return jsonResponse({ payment_reviews: [] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await screen.findByRole('heading', { name: 'Payment settings' })
    const facts = document.querySelector('.payments-facts')
    expect(facts?.textContent).toContain('Price display')
    expect(facts?.textContent).toContain('Standard')
    expect(facts?.textContent).toContain('Not needed')
    const intro = document.querySelector('.reentry-intro')?.textContent ?? ''
    expect(intro).toContain('not needed for this bar')
    const body = document.body.textContent ?? ''
    expect(body).not.toContain('Legacy (/100)')
    expect(body).not.toContain('Minor units')
    expect(body).not.toContain('exponent groups')
    expect(body).not.toContain('minor-unit display')
    expect(body).not.toContain('integer minor units')
  })

  it('enables and disables payments without sending a mode change', async () => {
    let current = barPayload({
      payments_configured: true,
      price_exponent_mode: 'minor_units',
    })
    const { calls } = installFetch((url, method, body) => {
      if (url === '/api/admin/bar' && method === 'GET') return jsonResponse(current)
      if (url === '/api/admin/bar' && method === 'PATCH') {
        const payload = JSON.parse(body ?? '{}') as { payments_enabled: boolean }
        current = { ...current, payments_enabled: payload.payments_enabled }
        return jsonResponse(current)
      }
      if (url === '/api/staff/menu/drinks') return jsonResponse(drinksPayload([]))
      if (url.startsWith('/api/admin/payment-reviews')) {
        return jsonResponse({ payment_reviews: [] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await screen.findByRole('heading', { name: 'Payment settings' })
    fireEvent.click(screen.getByRole('button', { name: 'Enable payments' }))
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Disable payments' })).toBeTruthy()
    })
    expect(document.querySelector('.payments-facts')?.textContent).toContain('Enabled')
    fireEvent.click(screen.getByRole('button', { name: 'Disable payments' }))
    await waitFor(() => {
      expect(screen.getByRole('button', { name: 'Enable payments' })).toBeTruthy()
    })
    expect(current.price_exponent_mode).toBe('minor_units')
    const patches = calls.filter((call) => call.method === 'PATCH')
    expect(patches.map((call) => JSON.parse(call.body ?? '{}'))).toEqual([
      { payments_enabled: true },
      { payments_enabled: false },
    ])
  })

  it('warns on an unsupported currency and surfaces 422 enable errors', async () => {
    const bar = barPayload({ currency: 'CHF', payments_configured: true })
    installFetch((url, method) => {
      if (url === '/api/admin/bar' && method === 'GET') return jsonResponse(bar)
      if (url === '/api/admin/bar' && method === 'PATCH') {
        return jsonResponse({ detail: 'Unsupported currency' }, 422)
      }
      if (url === '/api/staff/menu/drinks') return jsonResponse(drinksPayload([]))
      if (url.startsWith('/api/admin/payment-reviews')) {
        return jsonResponse({ payment_reviews: [] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await screen.findByRole('heading', { name: 'Payment settings' })
    expect(screen.getByText(/Currency CHF is not supported for payments/i)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Enable payments' }))
    expect(await screen.findByRole('alert')).toHaveProperty(
      'textContent',
      'Unsupported currency',
    )
  })

  it('redirects to login when the admin session is missing', async () => {
    installFetch((url) => {
      if (url === '/api/admin/bar') {
        return jsonResponse({ detail: 'Not authenticated' }, 401)
      }
      if (url === '/api/staff/menu/drinks') {
        return jsonResponse({ detail: 'Not authenticated' }, 401)
      }
      if (url.startsWith('/api/admin/payment-reviews')) {
        return jsonResponse({ detail: 'Not authenticated' }, 401)
      }
      throw new Error(`Unexpected fetch: ${url}`)
    })

    renderWithRoutes()
    expect(await screen.findByText('Login screen')).toBeTruthy()
  })
})

describe('AdminPaymentsPage price re-entry', () => {
  it('requires re-entry for a zero-decimal legacy bar and submits minor-unit prices', async () => {
    const bar = barPayload({
      currency: 'JPY',
      price_exponent_mode: 'legacy_100',
      payments_configured: true,
      menu_version: 4,
      menu_digest: 'digest-4',
    })
    const updated = barPayload({
      currency: 'JPY',
      price_exponent_mode: 'minor_units',
      payments_configured: true,
      menu_version: 6,
      menu_digest: 'digest-6',
    })
    let currentBar = bar
    const { calls } = installFetch((url, method, body) => {
      if (url === '/api/admin/bar' && method === 'GET') return jsonResponse(currentBar)
      if (url === '/api/staff/menu/drinks') {
        return jsonResponse(
          drinksPayload([
            { id: 'drink-sake', name: 'Sake', price_cents: currentBar === bar ? 1200 : 500 },
            { id: 'drink-water', name: 'Water', price_cents: 0 },
          ]),
        )
      }
      if (url.startsWith('/api/admin/payment-reviews')) {
        return jsonResponse({ payment_reviews: [] })
      }
      if (url === '/api/admin/bar/price-reentry' && method === 'POST') {
        expect(JSON.parse(body ?? '{}')).toEqual({
          currency: 'JPY',
          base_menu_version: 4,
          base_menu_digest: 'digest-4',
          prices: [
            { drink_id: 'drink-sake', price_cents: 500 },
            { drink_id: 'drink-water', price_cents: 0 },
          ],
        })
        currentBar = updated
        return jsonResponse(updated)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await screen.findByRole('heading', { name: 'Price re-entry' })
    expect(document.querySelector('.payments-facts')?.textContent).toContain('Standard')
    expect(document.querySelector('.payments-facts')?.textContent).toContain('Needed')
    expect(
      screen.getByText(
        "JPY prices use whole numbers, so your menu prices need to be re-entered before enabling payments. Enter every menu item's price below.",
      ),
    ).toBeTruthy()
    const sakeInput = screen.getByLabelText('Price for Sake') as HTMLInputElement
    expect(sakeInput.getAttribute('step')).toBe('1')

    fireEvent.change(sakeInput, { target: { value: 'abc' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save menu prices' }))
    expect(await screen.findByRole('alert')).toHaveProperty(
      'textContent',
      'Enter a valid price for Sake.',
    )
    expect(calls.some((call) => call.url === '/api/admin/bar/price-reentry')).toBe(false)

    fireEvent.change(sakeInput, { target: { value: '500' } })
    fireEvent.change(screen.getByLabelText('Price for Water'), { target: { value: '0' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save menu prices' }))

    expect(await screen.findByRole('status')).toHaveProperty(
      'textContent',
      'Prices saved. Your menu prices are now updated.',
    )
    await waitFor(() => {
      const facts = document.querySelector('.payments-facts')?.textContent
      expect(facts).toContain('Updated for payments')
      expect(facts).toContain('Done')
    })
    expect(
      calls.filter((call) => call.method === 'PATCH').every((call) => !call.url.includes('bar')),
    ).toBe(true)
  })

  it('cancels an optional re-entry form and clears inputs and errors', async () => {
    const bar = barPayload({ currency: 'USD', payments_configured: true })
    const { calls } = installFetch((url, method) => {
      if (url === '/api/admin/bar' && method === 'GET') return jsonResponse(bar)
      if (url === '/api/staff/menu/drinks') {
        return jsonResponse(drinksPayload([{ id: 'drink-1', name: 'Negroni', price_cents: 1200 }]))
      }
      if (url.startsWith('/api/admin/payment-reviews')) {
        return jsonResponse({ payment_reviews: [] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await screen.findByRole('heading', { name: 'Price re-entry' })
    expect(
      screen.getByText(/not needed for this bar/i),
    ).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Re-enter menu prices (optional)' }))
    const input = screen.getByLabelText('Price for Negroni') as HTMLInputElement
    fireEvent.change(input, { target: { value: 'bad' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save menu prices' }))
    expect(await screen.findByRole('alert')).toHaveProperty(
      'textContent',
      'Enter a valid price for Negroni.',
    )

    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByLabelText('Price for Negroni')).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
    expect(
      screen.getByRole('button', { name: 'Re-enter menu prices (optional)' }),
    ).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Re-enter menu prices (optional)' }))
    expect((screen.getByLabelText('Price for Negroni') as HTMLInputElement).value).toBe('')
    expect(calls.filter((call) => call.url === '/api/admin/bar/price-reentry')).toHaveLength(0)
  })

  it('cancels a required re-entry form without changing the bar', async () => {
    const bar = barPayload({
      currency: 'JPY',
      price_exponent_mode: 'legacy_100',
      payments_configured: true,
    })
    const { calls } = installFetch((url, method) => {
      if (url === '/api/admin/bar' && method === 'GET') return jsonResponse(bar)
      if (url === '/api/staff/menu/drinks') {
        return jsonResponse(drinksPayload([{ id: 'drink-1', name: 'Sake', price_cents: 1200 }]))
      }
      if (url.startsWith('/api/admin/payment-reviews')) {
        return jsonResponse({ payment_reviews: [] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const input = await screen.findByLabelText('Price for Sake')
    fireEvent.change(input, { target: { value: '500' } })
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))

    expect(screen.queryByLabelText('Price for Sake')).toBeNull()
    expect(screen.getByRole('button', { name: 'Re-enter menu prices' })).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Re-enter menu prices' }))
    expect((screen.getByLabelText('Price for Sake') as HTMLInputElement).value).toBe('')
    expect(
      calls.filter(
        (call) => call.method !== 'GET' && call.url.includes('/api/admin/bar'),
      ),
    ).toHaveLength(0)
  })

  it('uses the shared minor_units parser for a requested two-decimal re-entry', async () => {
    const bar = barPayload({ currency: 'USD', payments_configured: true })
    const updated = barPayload({
      currency: 'USD',
      price_exponent_mode: 'minor_units',
      payments_configured: true,
    })
    let currentBar = bar
    const { calls } = installFetch((url, method, body) => {
      if (url === '/api/admin/bar' && method === 'GET') return jsonResponse(currentBar)
      if (url === '/api/staff/menu/drinks') {
        return jsonResponse(drinksPayload([{ id: 'drink-1', name: 'Negroni', price_cents: 1200 }]))
      }
      if (url.startsWith('/api/admin/payment-reviews')) {
        return jsonResponse({ payment_reviews: [] })
      }
      if (url === '/api/admin/bar/price-reentry' && method === 'POST') {
        expect(JSON.parse(body ?? '{}').prices).toEqual([
          { drink_id: 'drink-1', price_cents: 1250 },
        ])
        currentBar = updated
        return jsonResponse(updated)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await screen.findByRole('heading', { name: 'Price re-entry' })
    expect(screen.queryByLabelText('Price for Negroni')).toBeNull()
    expect(
      screen.getByText(/not needed for this bar/i),
    ).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Re-enter menu prices (optional)' }))
    const input = screen.getByLabelText('Price for Negroni') as HTMLInputElement
    expect(input.getAttribute('step')).toBe('0.01')
    fireEvent.change(input, { target: { value: '12.50' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save menu prices' }))
    expect(await screen.findByRole('status')).toHaveProperty(
      'textContent',
      'Prices saved. Your menu prices are now updated.',
    )
    expect(calls.some((call) => call.url === '/api/admin/bar/price-reentry')).toBe(true)
  })

  it('reloads the menu and base version after a stale conflict, then reconfirms', async () => {
    const bar = barPayload({
      currency: 'JPY',
      price_exponent_mode: 'legacy_100',
      payments_configured: true,
      menu_version: 1,
      menu_digest: 'old-digest',
    })
    const refreshed = barPayload({
      currency: 'JPY',
      price_exponent_mode: 'legacy_100',
      payments_configured: true,
      menu_version: 2,
      menu_digest: 'new-digest',
    })
    const updated = barPayload({
      currency: 'JPY',
      price_exponent_mode: 'minor_units',
      payments_configured: true,
      menu_version: 3,
      menu_digest: 'final-digest',
    })
    let currentBar = bar
    let attempts = 0
    const posts: Array<Record<string, unknown>> = []
    installFetch((url, method, body) => {
      if (url === '/api/admin/bar' && method === 'GET') return jsonResponse(currentBar)
      if (url === '/api/staff/menu/drinks') {
        return jsonResponse(drinksPayload([{ id: 'drink-1', name: 'Sake', price_cents: 1200 }]))
      }
      if (url.startsWith('/api/admin/payment-reviews')) {
        return jsonResponse({ payment_reviews: [] })
      }
      if (url === '/api/admin/bar/price-reentry' && method === 'POST') {
        attempts += 1
        posts.push(JSON.parse(body ?? '{}') as Record<string, unknown>)
        if (attempts === 1) {
          currentBar = refreshed
          return jsonResponse({ detail: 'Menu version is stale' }, 409)
        }
        currentBar = updated
        return jsonResponse(updated)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const input = await screen.findByLabelText('Price for Sake')
    fireEvent.change(input, { target: { value: '500' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save menu prices' }))

    expect(await screen.findByRole('alert')).toHaveProperty(
      'textContent',
      'Menu changed while you were entering prices. Prices were reloaded — review and submit again to confirm.',
    )
    expect(posts[0].base_menu_version).toBe(1)
    expect(posts[0].base_menu_digest).toBe('old-digest')

    fireEvent.click(screen.getByRole('button', { name: 'Save menu prices' }))
    expect(await screen.findByRole('status')).toHaveProperty(
      'textContent',
      'Prices saved. Your menu prices are now updated.',
    )
    expect(posts[1].base_menu_version).toBe(2)
    expect(posts[1].base_menu_digest).toBe('new-digest')
    expect(posts[1].prices).toEqual([{ drink_id: 'drink-1', price_cents: 500 }])
  })

  it('shows a plain-language price example in the re-entry hint', async () => {
    installFetch((url, method) => {
      if (url === '/api/admin/bar' && method === 'GET') {
        return jsonResponse(barPayload({ currency: 'USD', payments_configured: true }))
      }
      if (url === '/api/staff/menu/drinks') {
        return jsonResponse(
          drinksPayload([{ id: 'drink-1', name: 'Negroni', price_cents: 1200 }]),
        )
      }
      if (url.startsWith('/api/admin/payment-reviews')) {
        return jsonResponse({ payment_reviews: [] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    const first = renderPage()
    await screen.findByRole('heading', { name: 'Price re-entry' })
    fireEvent.click(screen.getByRole('button', { name: 'Re-enter menu prices (optional)' }))
    const usdHint = document.querySelector('.reentry-hint')?.textContent ?? ''
    expect(usdHint).toContain('for example 12.50')
    expect(usdHint).not.toContain('integer minor units')
    first.unmount()

    installFetch((url, method) => {
      if (url === '/api/admin/bar' && method === 'GET') {
        return jsonResponse(barPayload({ currency: 'JPY', payments_configured: true }))
      }
      if (url === '/api/staff/menu/drinks') {
        return jsonResponse(
          drinksPayload([{ id: 'drink-1', name: 'Sake', price_cents: 500 }]),
        )
      }
      if (url.startsWith('/api/admin/payment-reviews')) {
        return jsonResponse({ payment_reviews: [] })
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await screen.findByRole('heading', { name: 'Price re-entry' })
    await waitFor(() => {
      expect(document.querySelector('.reentry-hint')).not.toBeNull()
    })
    const jpyHint = document.querySelector('.reentry-hint')?.textContent ?? ''
    expect(jpyHint).toContain('for example 500')
  })
})

describe('AdminPaymentsPage payment reviews', () => {
  function makeReview(overrides: Partial<ReviewPayload>): ReviewPayload {
    return {
      id: 'review-1',
      order_id: 'order-1',
      payment_session_id: 'session-1',
      source: 'webhook',
      reason: 'metadata_mismatch',
      detail: 'bounded detail',
      resolution_status: 'open',
      created_at: '2026-12-28T12:00:00Z',
      resolved_at: null,
      ...overrides,
    }
  }

  it('filters, resolves, and ignores reviews without leaking extra fields', async () => {
    const reviews = new Map<string, ReviewPayload>([
      [
        'review-1',
        makeReview({
          id: 'review-1',
          guest_name: 'Secret Guest',
          bar_id: 'other-bar',
        }),
      ],
      [
        'review-2',
        makeReview({
          id: 'review-2',
          order_id: null,
          payment_session_id: 'session-2',
          source: 'expire',
          reason: 'expire_failure',
          detail: 'expire retry exhausted',
        }),
      ],
      [
        'review-3',
        makeReview({
          id: 'review-3',
          order_id: 'order-3',
          payment_session_id: null,
          source: 'reconcile',
          reason: 'provider_ambiguity',
          detail: 'provider ambiguous',
          resolution_status: 'resolved',
          resolved_at: '2026-12-28T12:05:00Z',
        }),
      ],
    ])
    const { calls } = installFetch((url, method, body) => {
      if (url === '/api/admin/bar' && method === 'GET') return jsonResponse(barPayload())
      if (url === '/api/staff/menu/drinks') return jsonResponse(drinksPayload([]))
      if (url.startsWith('/api/admin/payment-reviews?') || url === '/api/admin/payment-reviews') {
        const status = new URL(url, 'http://localhost').searchParams.get('status')
        const list = [...reviews.values()]
          .filter((review) => status === null || review.resolution_status === status)
          .map((review) => (review.id === 'review-1' ? { ...review } : review))
        return jsonResponse({ payment_reviews: list })
      }
      if (url.startsWith('/api/admin/payment-reviews/') && method === 'PATCH') {
        const id = decodeURIComponent(url.split('/').pop() ?? '')
        const review = reviews.get(id)
        if (!review) {
          return jsonResponse({ detail: 'Payment review not found' }, 404)
        }
        const resolution = JSON.parse(body ?? '{}').resolution_status as string
        const updated = {
          ...review,
          resolution_status: resolution,
          resolved_at: '2026-12-28T12:10:00Z',
        }
        reviews.set(id, updated)
        return jsonResponse(updated)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    await screen.findByRole('heading', { name: 'Payment reviews' })
    const list = await screen.findByRole('list', { name: 'Payment reviews' })
    expect(within(list).getAllByRole('listitem')).toHaveLength(2)
    expect(list.textContent).toContain('metadata_mismatch')
    expect(list.textContent).toContain('order-1')
    expect(list.textContent).toContain('session-1')
    expect(list.textContent).toContain('bounded detail')
    expect(document.body.textContent).not.toContain('Secret Guest')
    expect(document.body.textContent).not.toContain('other-bar')

    const first = within(list).getByText('metadata_mismatch').closest('li')
    if (!first) throw new Error('Missing review card')
    fireEvent.click(within(first).getByRole('button', { name: 'Resolve' }))
    await waitFor(() => {
      expect(within(list).getAllByRole('listitem')).toHaveLength(1)
    })
    const resolveCall = calls.find((call) => call.method === 'PATCH')
    expect(resolveCall?.url).toBe('/api/admin/payment-reviews/review-1')
    expect(JSON.parse(resolveCall?.body ?? '{}')).toEqual({ resolution_status: 'resolved' })

    const second = within(list).getByText('expire_failure').closest('li')
    if (!second) throw new Error('Missing second review card')
    fireEvent.click(within(second).getByRole('button', { name: 'Ignore' }))
    await waitFor(() => {
      expect(screen.getByText('No open payment reviews.')).toBeTruthy()
    })

    fireEvent.change(screen.getByLabelText('Review status'), { target: { value: 'resolved' } })
    await waitFor(() => {
      expect(
        calls.some((call) => call.url === '/api/admin/payment-reviews?status=resolved'),
      ).toBe(true)
    })
    expect(await screen.findByText('provider_ambiguity')).toBeTruthy()
    expect(screen.getByText('metadata_mismatch')).toBeTruthy()

    fireEvent.change(screen.getByLabelText('Review status'), { target: { value: 'ignored' } })
    expect(await screen.findByText('expire_failure')).toBeTruthy()
    expect(
      calls.some((call) => call.url === '/api/admin/payment-reviews?status=ignored'),
    ).toBe(true)
  })

  it('shows an error and reloads the queue when a cross-bar review update returns 404', async () => {
    let listCalls = 0
    installFetch((url, method) => {
      if (url === '/api/admin/bar' && method === 'GET') return jsonResponse(barPayload())
      if (url === '/api/staff/menu/drinks') return jsonResponse(drinksPayload([]))
      if (url.startsWith('/api/admin/payment-reviews?')) {
        listCalls += 1
        return jsonResponse({
          payment_reviews: [
            {
              id: 'review-other-bar',
              order_id: 'order-1',
              payment_session_id: 'session-1',
              source: 'webhook',
              reason: 'late_settlement',
              detail: 'late paid event',
              resolution_status: 'open',
              created_at: '2026-12-28T12:00:00Z',
              resolved_at: null,
            },
          ],
        })
      }
      if (url.startsWith('/api/admin/payment-reviews/') && method === 'PATCH') {
        return jsonResponse({ detail: 'Payment review not found' }, 404)
      }
      throw new Error(`Unexpected fetch: ${method} ${url}`)
    })

    renderPage()
    const list = await screen.findByRole('list', { name: 'Payment reviews' })
    fireEvent.click(within(list).getByRole('button', { name: 'Resolve' }))
    expect(await screen.findByRole('alert')).toHaveProperty(
      'textContent',
      'Payment review not found',
    )
    await waitFor(() => {
      expect(listCalls).toBeGreaterThanOrEqual(2)
    })
  })
})
