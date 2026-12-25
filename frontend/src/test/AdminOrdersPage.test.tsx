import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import AdminOrdersPage from '../pages/AdminOrdersPage'

const barPayload = {
  id: 'history-bar',
  slug: 'history-bar',
  name: 'History Bar',
  tagline: '',
  currency: 'USD',
  payments_enabled: false,
}

function createOrder(overrides: Record<string, unknown> = {}) {
  return {
    id: 'order-1',
    guest_name: 'Recent Guest',
    status: 'served',
    payment_status: 'not_required',
    total_cents: 1200,
    note: '',
    created_at: '2026-12-21T00:15:00Z',
    updated_at: '2026-12-21T00:15:00Z',
    items: [
      {
        id: 'item-1',
        drink_id: null,
        drink_name: 'Negroni',
        unit_price_cents: 1200,
        quantity: 1,
        note: '',
      },
    ],
    ...overrides,
  }
}

function jsonResponse(body: unknown, status = 200) {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  }
}

function ordersResponse(orders: unknown[], total: number, offset = 0) {
  return jsonResponse({ orders, total, limit: 20, offset })
}

function installFetch(ordersHandler: (params: URLSearchParams) => ReturnType<typeof jsonResponse>) {
  const calls: { url: string; params: URLSearchParams }[] = []
  const mockFetch = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    const params = new URL(url, 'http://localhost').searchParams
    if (url.startsWith('/api/admin/bar')) {
      return jsonResponse(barPayload)
    }
    if (url.startsWith('/api/admin/orders')) {
      calls.push({ url, params })
      return ordersHandler(params)
    }
    throw new Error(`Unexpected fetch: ${url}`)
  })
  vi.stubGlobal('fetch', mockFetch)
  return { calls }
}

function renderPage() {
  return render(
    <MemoryRouter>
      <AdminOrdersPage />
    </MemoryRouter>,
  )
}

describe('AdminOrdersPage payment display', () => {
  it('renders shared payment labels with an explicit Payment prefix', async () => {
    const statuses = ['not_required', 'unpaid', 'paid', 'comped', 'void']
    const orders = statuses.map((payment_status, index) =>
      createOrder({
        id: `order-${payment_status}`,
        guest_name: `Guest ${payment_status}`,
        payment_status,
        total_cents: payment_status === 'not_required' ? 1200 : index === 1 ? 0 : 500,
      }),
    )
    installFetch(() => ordersResponse(orders, orders.length))

    renderPage()
    await screen.findByText('Guest not_required')

    expect(screen.getByText('Payment: No payment')).toBeTruthy()
    expect(screen.getByText('Payment: Unpaid')).toBeTruthy()
    expect(screen.getByText('Payment: Paid')).toBeTruthy()
    expect(screen.getByText('Payment: Comp')).toBeTruthy()
    expect(screen.getByText('Payment: Void')).toBeTruthy()
    expect(screen.queryByText('Not required')).toBeNull()
    expect(screen.queryByText('Comped')).toBeNull()
    const twelveDollarSummary = screen.getByText('Guest not_required').closest('summary')
    const freeSummary = screen.getByText('Guest unpaid').closest('summary')
    expect(twelveDollarSummary?.querySelector('.order-total')?.textContent).toBe('$12.00')
    expect(freeSummary?.querySelector('.order-total')?.textContent).toBe('Free')
  })

  it('falls back to the raw status for an unknown payment status', async () => {
    installFetch(() =>
      ordersResponse([createOrder({ payment_status: 'awaiting_transfer' })], 1),
    )

    renderPage()
    await screen.findByText('Recent Guest')

    expect(screen.getByText('Payment: awaiting_transfer')).toBeTruthy()
  })
})

describe('AdminOrdersPage row disclosure', () => {
  it('shows a visible expand affordance on each order row', async () => {
    installFetch(() => ordersResponse([createOrder()], 1))

    renderPage()
    await screen.findByText('Recent Guest')

    const showText = screen.getByText('Show items')
    const hint = showText.closest('.details-hint')
    expect(hint).not.toBeNull()
    expect(hint?.getAttribute('aria-hidden')).toBe('true')
    expect(hint?.contains(screen.getByText('▸'))).toBe(true)
    expect(hint?.contains(screen.getByText('Hide items'))).toBe(true)

    const summary = hint?.closest('summary')
    expect(summary).not.toBeNull()
    expect(summary?.contains(showText)).toBe(true)
  })
})

describe('AdminOrdersPage date filters', () => {
  it('filters by date range with status, resets offset, and repeats filters on load more', async () => {
    const { calls } = installFetch((params) => {
      const hasDates = params.has('start') || params.has('end')
      const status = params.get('status') ?? ''
      const offset = Number(params.get('offset') ?? '0')
      if (hasDates && status === 'served') {
        return ordersResponse([], 0, offset)
      }
      if (hasDates) {
        const orders =
          offset === 0
            ? [createOrder({ id: 'date-1', guest_name: 'Date Guest 1' })]
            : [createOrder({ id: 'date-2', guest_name: 'Date Guest 2' })]
        return ordersResponse(orders, 2, offset)
      }
      return ordersResponse([createOrder()], 1, offset)
    })

    renderPage()
    await screen.findByText('Recent Guest')
    expect(screen.queryByRole('button', { name: 'Clear dates' })).toBeNull()

    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-12-01' } })
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-12-01' } })

    await waitFor(() => {
      const last = calls.at(-1)
      expect(last?.params.get('start')).toBe('2026-12-01')
      expect(last?.params.get('end')).toBe('2026-12-01')
      expect(last?.params.get('offset')).toBe('0')
      expect(last?.params.get('status')).toBeNull()
    })
    await screen.findByText('Date Guest 1')
    expect(screen.getByText('Showing 1 of 2 orders')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
    await waitFor(() => {
      const last = calls.at(-1)
      expect(last?.params.get('offset')).toBe('1')
      expect(last?.params.get('start')).toBe('2026-12-01')
      expect(last?.params.get('end')).toBe('2026-12-01')
      expect(last?.params.get('status')).toBeNull()
    })
    await screen.findByText('Date Guest 2')

    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'served' } })
    await waitFor(() => {
      const last = calls.at(-1)
      expect(last?.params.get('status')).toBe('served')
      expect(last?.params.get('start')).toBe('2026-12-01')
      expect(last?.params.get('end')).toBe('2026-12-01')
      expect(last?.params.get('offset')).toBe('0')
    })
    await screen.findByText('No orders with this status.')
    expect(screen.queryByText('No orders in this date range.')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Clear dates' }))
    await waitFor(() => {
      const last = calls.at(-1)
      expect(last?.params.get('status')).toBe('served')
      expect(last?.params.get('start')).toBeNull()
      expect(last?.params.get('end')).toBeNull()
      expect(last?.params.get('offset')).toBe('0')
    })
    await screen.findByText('Recent Guest')
    expect(screen.queryByText('No orders with this status.')).toBeNull()
    expect((screen.getByLabelText('From') as HTMLInputElement).value).toBe('')
    expect((screen.getByLabelText('To') as HTMLInputElement).value).toBe('')
    expect(screen.queryByRole('button', { name: 'Clear dates' })).toBeNull()
  })

  it('shows inline error for rejected date range and recovers after clearing', async () => {
    const { calls } = installFetch((params) => {
      const start = params.get('start')
      const end = params.get('end')
      if (start && end && start > end) {
        return jsonResponse({ detail: 'start must be before end' }, 422)
      }
      if (start || end) {
        return ordersResponse([], 0)
      }
      return ordersResponse([createOrder()], 1)
    })

    renderPage()
    await screen.findByText('Recent Guest')

    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-12-02' } })
    await screen.findByText('No orders in this date range.')
    expect(screen.getByText('Showing 0 of 0 orders')).toBeTruthy()

    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-12-02' } })
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-12-21' } })

    const alert = await screen.findByRole('alert')
    expect(alert.textContent).toBe('Start date must be on or before end date.')
    expect(screen.queryByRole('list', { name: 'Orders' })).toBeNull()
    expect(screen.queryByText(/Showing/)).toBeNull()
    expect(screen.queryByText('No orders in this date range.')).toBeNull()

    fireEvent.click(screen.getByRole('button', { name: 'Clear dates' }))
    await waitFor(() => {
      expect(screen.queryByRole('alert')).toBeNull()
    })
    await screen.findByText('Recent Guest')
    const last = calls.at(-1)
    expect(last?.params.get('start')).toBeNull()
    expect(last?.params.get('end')).toBeNull()
    expect(last?.params.get('offset')).toBe('0')
    expect((screen.getByLabelText('From') as HTMLInputElement).value).toBe('')
    expect((screen.getByLabelText('To') as HTMLInputElement).value).toBe('')
  })
})
