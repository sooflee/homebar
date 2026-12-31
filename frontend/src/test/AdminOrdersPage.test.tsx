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

const nodeEnv = (
  globalThis as unknown as { process: { env: Record<string, string | undefined> } }
).process.env

function setTimezone(timezone: string): () => void {
  const previous = nodeEnv.TZ
  nodeEnv.TZ = timezone
  return () => {
    if (previous === undefined) {
      delete nodeEnv.TZ
    } else {
      nodeEnv.TZ = previous
    }
  }
}

function localDateBound(date: string, endOfDay: boolean): string {
  const [year, month, day] = date.split('-').map(Number)
  const value = new Date(
    year,
    month - 1,
    day,
    endOfDay ? 23 : 0,
    endOfDay ? 59 : 0,
    endOfDay ? 59 : 0,
  )
  return value.toISOString().replace(/\.\d{3}Z$/, 'Z')
}

type TablePayload = { id: string; label: string; is_active?: boolean }

function installFetch(
  ordersHandler: (params: URLSearchParams) => ReturnType<typeof jsonResponse>,
  bar: typeof barPayload = barPayload,
  tables: TablePayload[] | { status: number; body: unknown } = [],
) {
  const calls: { url: string; params: URLSearchParams }[] = []
  const mockFetch = vi.fn(async (input: RequestInfo | URL) => {
    const url = String(input)
    const params = new URL(url, 'http://localhost').searchParams
    if (url.startsWith('/api/admin/bar')) {
      return jsonResponse(bar)
    }
    if (url.startsWith('/api/admin/tables')) {
      if (Array.isArray(tables)) {
        return jsonResponse({ tables })
      }
      return jsonResponse(tables.body, tables.status)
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

    expect(screen.getByText('Payment: Not required')).toBeTruthy()
    expect(screen.getByText('Payment: Unpaid')).toBeTruthy()
    expect(screen.getByText('Payment: Paid')).toBeTruthy()
    expect(screen.getByText('Payment: Comp')).toBeTruthy()
    expect(screen.getByText('Payment: Void')).toBeTruthy()
    expect(screen.queryByText('Payment: No payment')).toBeNull()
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

    const startBound = localDateBound('2026-12-01', false)
    const endBound = localDateBound('2026-12-01', true)

    renderPage()
    await screen.findByText('Recent Guest')
    expect(screen.getByText('Dates use your local time.')).toBeTruthy()
    expect(screen.queryByRole('button', { name: 'Clear dates' })).toBeNull()

    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-12-01' } })
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-12-01' } })

    await waitFor(() => {
      const last = calls.at(-1)
      expect(last?.params.get('start')).toBe(startBound)
      expect(last?.params.get('end')).toBe(endBound)
      expect(last?.params.get('offset')).toBe('0')
      expect(last?.params.get('status')).toBeNull()
    })
    await screen.findByText('Date Guest 1')
    expect(screen.getByText('Showing 1 of 2 orders')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
    await waitFor(() => {
      const last = calls.at(-1)
      expect(last?.params.get('offset')).toBe('1')
      expect(last?.params.get('start')).toBe(startBound)
      expect(last?.params.get('end')).toBe(endBound)
      expect(last?.params.get('status')).toBeNull()
    })
    await screen.findByText('Date Guest 2')

    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'served' } })
    await waitFor(() => {
      const last = calls.at(-1)
      expect(last?.params.get('status')).toBe('served')
      expect(last?.params.get('start')).toBe(startBound)
      expect(last?.params.get('end')).toBe(endBound)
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

  it('converts picked local calendar dates to UTC timestamp bounds', async () => {
    const restoreTz = setTimezone('America/Los_Angeles')
    try {
      const { calls } = installFetch((params) => {
        const offset = Number(params.get('offset') ?? '0')
        if (params.has('start') || params.has('end')) {
          return ordersResponse(
            [createOrder({ id: `date-${offset}`, guest_name: `Date Guest ${offset + 1}` })],
            2,
            offset,
          )
        }
        return ordersResponse([createOrder()], 1, offset)
      })

      renderPage()
      await screen.findByText('Recent Guest')

      fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-12-01' } })
      fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-12-01' } })

      await waitFor(() => {
        const last = calls.at(-1)
        expect(last?.params.get('start')).toBe('2026-12-01T08:00:00Z')
        expect(last?.params.get('end')).toBe('2026-12-02T07:59:59Z')
        expect(last?.params.get('offset')).toBe('0')
      })
      await screen.findByText('Date Guest 1')

      fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
      await waitFor(() => {
        const last = calls.at(-1)
        expect(last?.params.get('start')).toBe('2026-12-01T08:00:00Z')
        expect(last?.params.get('end')).toBe('2026-12-02T07:59:59Z')
        expect(last?.params.get('offset')).toBe('1')
      })
      await screen.findByText('Date Guest 2')
    } finally {
      restoreTz()
    }
  })

  it("uses the selected local day's DST offset", async () => {
    const restoreTz = setTimezone('America/Los_Angeles')
    try {
      const { calls } = installFetch((params) => {
        if (params.has('start') || params.has('end')) {
          return ordersResponse([createOrder({ guest_name: 'DST Guest' })], 1)
        }
        return ordersResponse([createOrder()], 1)
      })

      renderPage()
      await screen.findByText('Recent Guest')

      fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-03-08' } })
      fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-03-08' } })

      await waitFor(() => {
        const last = calls.at(-1)
        expect(last?.params.get('start')).toBe('2026-03-08T08:00:00Z')
        expect(last?.params.get('end')).toBe('2026-03-09T06:59:59Z')
      })
      await screen.findByText('DST Guest')
    } finally {
      restoreTz()
    }
  })
})

describe('AdminOrdersPage money snapshots', () => {
  const yenBar = { ...barPayload, currency: 'JPY', price_exponent_mode: 'minor_units' }

  it('renders order and item totals with their snapshots after a bar mode change', async () => {
    const legacyOrder = createOrder({
      id: 'order-legacy',
      guest_name: 'Legacy Guest',
      currency: 'USD',
      price_exponent_mode: 'legacy_100',
      total_cents: 1200,
    })
    const yenOrder = createOrder({
      id: 'order-yen',
      guest_name: 'Yen Guest',
      currency: 'JPY',
      price_exponent_mode: 'minor_units',
      total_cents: 500,
      items: [
        {
          id: 'item-yen',
          drink_id: 'drink-sake',
          drink_name: 'Sake',
          unit_price_cents: 500,
          quantity: 1,
          note: '',
        },
      ],
    })
    installFetch(() => ordersResponse([legacyOrder, yenOrder], 2), yenBar)
    renderPage()

    await screen.findByText('Legacy Guest')
    const legacyRow = screen.getByText('Legacy Guest').closest('li')
    expect(legacyRow?.querySelector('.order-total')?.textContent).toBe('$12.00')
    expect(legacyRow?.querySelector('.item-total')?.textContent).toBe('$12.00')
    const yenRow = screen.getByText('Yen Guest').closest('li')
    expect(yenRow?.querySelector('.order-total')?.textContent).toBe('¥500')
    expect(yenRow?.querySelector('.item-total')?.textContent).toBe('¥500')
  })

  it('treats a NULL order mode as legacy_100 rather than the current bar mode', async () => {
    const order = createOrder({
      id: 'order-null',
      guest_name: 'Null Mode Guest',
      currency: 'JPY',
      price_exponent_mode: null,
      total_cents: 500,
      items: [
        {
          id: 'item-null',
          drink_id: 'drink-sake',
          drink_name: 'Sake',
          unit_price_cents: 500,
          quantity: 1,
          note: '',
        },
      ],
    })
    installFetch(() => ordersResponse([order], 1), yenBar)
    renderPage()

    await screen.findByText('Null Mode Guest')
    const row = screen.getByText('Null Mode Guest').closest('li')
    expect(row?.querySelector('.order-total')?.textContent).toBe('¥5')
    expect(row?.querySelector('.item-total')?.textContent).toBe('¥5')
  })
})

describe('AdminOrdersPage table display', () => {
  it('shows the table label in the row summary exactly once, collapsed and expanded', async () => {
    installFetch(() =>
      ordersResponse([createOrder({ table_id: 'table-4', table_label: '4' })], 1),
    )
    renderPage()

    await screen.findByText('Recent Guest')
    const row = screen.getByText('Recent Guest').closest('li')
    expect(row).not.toBeNull()
    const summary = row!.querySelector('summary')
    expect(summary).not.toBeNull()
    expect(summary?.textContent).toContain('Table 4')
    expect(summary?.querySelector('.table-badge')?.textContent).toBe('Table 4')
    expect(screen.getAllByText('Table 4')).toHaveLength(1)

    fireEvent.click(summary!)
    expect(row!.querySelector('.order-body .order-table')).toBeNull()
    expect(screen.getAllByText('Table 4')).toHaveLength(1)
  })

  it('omits the table label for legacy orders', async () => {
    installFetch(() => ordersResponse([createOrder({ table_id: null, table_label: null })], 1))
    renderPage()

    await screen.findByText('Recent Guest')
    expect(screen.queryByText(/^Table /)).toBeNull()
    const row = screen.getByText('Recent Guest').closest('li')
    expect(row?.querySelector('summary')?.textContent).not.toContain('Table')
  })
})

describe('AdminOrdersPage table filter', () => {
  const tablePayload: TablePayload[] = [
    { id: 'table-4', label: '4', is_active: true },
    { id: 'table-9', label: '9', is_active: false },
  ]

  it('populates options with defaults plus all tables in endpoint order', async () => {
    installFetch(() => ordersResponse([createOrder()], 1), barPayload, tablePayload)
    renderPage()

    await screen.findByText('Recent Guest')
    const select = screen.getByLabelText('Table') as HTMLSelectElement
    expect(Array.from(select.options).map((option) => option.textContent)).toEqual([
      'All tables',
      'Walk-up / unassigned',
      'Table 4',
      'Table 9',
    ])
    expect(Array.from(select.options).map((option) => option.value)).toEqual([
      '',
      'walkup',
      'table-4',
      'table-9',
    ])
  })

  it('sends table_id with status and dates, resets offset, and repeats filters on load more', async () => {
    const { calls } = installFetch(
      (params) => {
        const offset = Number(params.get('offset') ?? '0')
        if (params.get('table_id') === 'table-4') {
          const orders =
            offset === 0
              ? [createOrder({ id: 'table-order-1', guest_name: 'Table Guest 1' })]
              : [createOrder({ id: 'table-order-2', guest_name: 'Table Guest 2' })]
          return ordersResponse(orders, 2, offset)
        }
        return ordersResponse([createOrder()], 1, offset)
      },
      barPayload,
      tablePayload,
    )
    const startBound = localDateBound('2026-12-01', false)
    const endBound = localDateBound('2026-12-01', true)

    renderPage()
    await screen.findByText('Recent Guest')

    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'served' } })
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-12-01' } })
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-12-01' } })
    fireEvent.change(screen.getByLabelText('Table'), { target: { value: 'table-4' } })

    await waitFor(() => {
      const last = calls.at(-1)
      expect(last?.params.get('table_id')).toBe('table-4')
      expect(last?.params.get('status')).toBe('served')
      expect(last?.params.get('start')).toBe(startBound)
      expect(last?.params.get('end')).toBe(endBound)
      expect(last?.params.get('offset')).toBe('0')
    })
    await screen.findByText('Table Guest 1')
    expect(screen.getByText('Showing 1 of 2 orders')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
    await waitFor(() => {
      const last = calls.at(-1)
      expect(last?.params.get('table_id')).toBe('table-4')
      expect(last?.params.get('status')).toBe('served')
      expect(last?.params.get('start')).toBe(startBound)
      expect(last?.params.get('end')).toBe(endBound)
      expect(last?.params.get('offset')).toBe('1')
    })
    await screen.findByText('Table Guest 2')

    fireEvent.change(screen.getByLabelText('Table'), { target: { value: 'walkup' } })
    await waitFor(() => {
      const last = calls.at(-1)
      expect(last?.params.get('table_id')).toBe('walkup')
      expect(last?.params.get('status')).toBe('served')
      expect(last?.params.get('start')).toBe(startBound)
      expect(last?.params.get('end')).toBe(endBound)
      expect(last?.params.get('offset')).toBe('0')
    })
  })

  it('shows the table-specific empty message over status and date messages', async () => {
    installFetch(
      (params) => {
        if (params.get('table_id') || params.get('status')) {
          return ordersResponse([], 0)
        }
        return ordersResponse([createOrder()], 1)
      },
      barPayload,
      tablePayload,
    )
    renderPage()
    await screen.findByText('Recent Guest')

    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'pending' } })
    await screen.findByText('No orders with this status.')
    fireEvent.change(screen.getByLabelText('Table'), { target: { value: 'table-4' } })
    await screen.findByText('No orders for this table.')
    expect(screen.queryByText('No orders with this status.')).toBeNull()
    expect(screen.getByText('Showing 0 of 0 orders')).toBeTruthy()
  })

  it('treats a failed tables fetch as non-fatal and keeps default options', async () => {
    installFetch(
      () => ordersResponse([createOrder()], 1),
      barPayload,
      { status: 401, body: { detail: 'Not authenticated' } },
    )
    renderPage()

    await screen.findByText('Recent Guest')
    const select = screen.getByLabelText('Table') as HTMLSelectElement
    expect(Array.from(select.options).map((option) => option.value)).toEqual(['', 'walkup'])
  })
})

describe('AdminOrdersPage payment state and checkout link', () => {
  it('renders payment session state and checkout link when present', async () => {
    const order = createOrder({
      id: 'order-unpaid',
      guest_name: 'Unpaid Guest',
      payment_status: 'unpaid',
      payment_state: 'open',
      checkout_url: 'https://checkout.example/session',
      expires_at: '2099-01-01T00:00:00Z',
    })
    installFetch(() => ordersResponse([order], 1))
    renderPage()

    await screen.findByText('Unpaid Guest')
    const row = screen.getByText('Unpaid Guest').closest('li')
    expect(row?.textContent).toContain('Payment: Unpaid')
    expect(row?.textContent).toContain('Payment state: Open')
    const link = screen.getByRole('link', { name: 'Open checkout link' })
    expect(link.getAttribute('href')).toBe('https://checkout.example/session')
  })

  it('omits payment session fields and checkout link for legacy orders', async () => {
    installFetch(() =>
      ordersResponse(
        [createOrder({ payment_state: null, checkout_url: null, expires_at: null })],
        1,
      ),
    )
    renderPage()

    await screen.findByText('Recent Guest')
    expect(screen.queryByText(/Payment state:/)).toBeNull()
    expect(screen.queryByRole('link', { name: 'Open checkout link' })).toBeNull()
  })
})

describe('AdminOrdersPage comp/void audit display', () => {
  it('shows comp and void reasons with actor and time in expanded rows', async () => {
    const orders = [
      createOrder({
        id: 'order-comp',
        guest_name: 'Comp Guest',
        payment_status: 'comped',
        payment_action: {
          action: 'comp',
          reason: 'Spilled drink — remade',
          actor_role: 'bartender',
          created_at: '2026-12-21T00:10:00Z',
        },
      }),
      createOrder({
        id: 'order-void',
        guest_name: 'Void Guest',
        payment_status: 'void',
        payment_action: {
          action: 'void',
          reason: 'Guest left before paying',
          actor_role: 'server',
          created_at: '2026-12-21T00:11:00Z',
        },
      }),
    ]
    installFetch(() => ordersResponse(orders, orders.length))
    renderPage()
    await screen.findByText('Comp Guest')

    const compRow = screen.getByText('Comp Guest').closest('li')!
    fireEvent.click(compRow.querySelector('summary')!)
    expect(screen.getByText('Comp reason: Spilled drink — remade')).toBeTruthy()
    const compMeta = compRow.querySelector('.order-action-meta')
    expect(compMeta?.textContent).toContain('Comped by bartender')
    expect(compMeta?.querySelector('time')?.getAttribute('dateTime')).toBe(
      '2026-12-21T00:10:00Z',
    )
    expect(compMeta?.querySelector('time')?.textContent).toBe(
      new Date('2026-12-21T00:10:00Z').toLocaleString(),
    )

    const voidRow = screen.getByText('Void Guest').closest('li')!
    fireEvent.click(voidRow.querySelector('summary')!)
    expect(screen.getByText('Void reason: Guest left before paying')).toBeTruthy()
    const voidMeta = voidRow.querySelector('.order-action-meta')
    expect(voidMeta?.textContent).toContain('Voided by server')
    expect(voidMeta?.querySelector('time')?.getAttribute('dateTime')).toBe(
      '2026-12-21T00:11:00Z',
    )
  })

  it('hides empty reasons and leaves rows without action history unchanged', async () => {
    const orders = [
      createOrder({
        id: 'order-empty-reason',
        guest_name: 'Empty Reason Guest',
        payment_status: 'comped',
        payment_action: {
          action: 'comp',
          reason: '   ',
          actor_role: 'bartender',
          created_at: '2026-12-21T00:10:00Z',
        },
      }),
      createOrder({
        id: 'order-no-action',
        guest_name: 'No Action Guest',
        payment_action: null,
      }),
    ]
    installFetch(() => ordersResponse(orders, orders.length))
    renderPage()
    await screen.findByText('Empty Reason Guest')

    const emptyRow = screen.getByText('Empty Reason Guest').closest('li')!
    fireEvent.click(emptyRow.querySelector('summary')!)
    expect(emptyRow.querySelector('.order-action-meta')?.textContent).toContain(
      'Comped by bartender',
    )
    expect(emptyRow.querySelector('.order-action-reason')).toBeNull()
    expect(emptyRow.textContent).not.toMatch(/reason:/i)

    const plainRow = screen.getByText('No Action Guest').closest('li')!
    fireEvent.click(plainRow.querySelector('summary')!)
    expect(plainRow.querySelector('.order-action-meta')).toBeNull()
    expect(plainRow.querySelector('.order-action-reason')).toBeNull()
    expect(plainRow.textContent).not.toContain('Comped')
    expect(plainRow.textContent).not.toContain('Voided')
    expect(plainRow.textContent).not.toMatch(/reason:/i)
  })
})

describe('AdminOrdersPage text date inputs', () => {
  it('renders From and To date filters as text inputs with YYYY-MM-DD placeholders', async () => {
    installFetch(() => ordersResponse([createOrder()], 1))
    renderPage()
    await screen.findByText('Recent Guest')

    const from = screen.getByLabelText('From') as HTMLInputElement
    const to = screen.getByLabelText('To') as HTMLInputElement
    for (const input of [from, to]) {
      expect(input.type).toBe('text')
      expect(input.placeholder).toBe('YYYY-MM-DD')
      expect(input.getAttribute('autocomplete')).toBe('off')
      expect(input.value).toBe('')
    }
    expect(screen.getByText('Dates use your local time.')).toBeTruthy()
    expect(
      document.querySelectorAll('input[type="date"], input[type="datetime-local"]'),
    ).toHaveLength(0)
  })

  it('shows a format error and skips the orders request for malformed dates', async () => {
    const { calls } = installFetch(() => ordersResponse([createOrder()], 1))
    renderPage()
    await screen.findByText('Recent Guest')
    const callsBefore = calls.length

    const from = screen.getByLabelText('From') as HTMLInputElement
    fireEvent.change(from, { target: { value: '12/01/2026' } })
    expect((await screen.findByRole('alert')).textContent).toBe(
      'Dates must use YYYY-MM-DD format.',
    )
    expect(calls.length).toBe(callsBefore)
    expect(screen.queryByRole('list', { name: 'Orders' })).toBeNull()
    expect(screen.queryByText(/Showing/)).toBeNull()

    fireEvent.change(from, { target: { value: '2026-02-30' } })
    expect((await screen.findByRole('alert')).textContent).toBe(
      'Dates must use YYYY-MM-DD format.',
    )
    expect(calls.length).toBe(callsBefore)

    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'served' } })
    expect((await screen.findByRole('alert')).textContent).toBe(
      'Dates must use YYYY-MM-DD format.',
    )
    expect(calls.length).toBe(callsBefore)

    fireEvent.click(screen.getByRole('button', { name: 'Clear dates' }))
    await waitFor(() => {
      const last = calls.at(-1)
      expect(calls.length).toBeGreaterThan(callsBefore)
      expect(last?.params.get('status')).toBe('served')
      expect(last?.params.get('start')).toBeNull()
      expect(last?.params.get('end')).toBeNull()
      expect(last?.params.get('offset')).toBe('0')
    })
    await screen.findByText('Recent Guest')
    expect(screen.queryByRole('alert')).toBeNull()
    expect((screen.getByLabelText('From') as HTMLInputElement).value).toBe('')
    expect((screen.getByLabelText('To') as HTMLInputElement).value).toBe('')

    fireEvent.change(screen.getByLabelText('From'), { target: { value: 'bad' } })
    expect((await screen.findByRole('alert')).textContent).toBe(
      'Dates must use YYYY-MM-DD format.',
    )
    const callsAfterBad = calls.length
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-12-01' } })
    await waitFor(() => {
      const last = calls.at(-1)
      expect(calls.length).toBeGreaterThan(callsAfterBad)
      expect(last?.params.get('status')).toBe('served')
      expect(last?.params.get('start')).toBe(localDateBound('2026-12-01', false))
      expect(last?.params.get('offset')).toBe('0')
    })
    await screen.findByText('Recent Guest')
    expect(screen.queryByRole('alert')).toBeNull()
  })
})

describe('AdminOrdersPage guest name search', () => {
  it('sends trimmed guest_name with other filters, resets offset, and repeats the search on load more', async () => {
    const { calls } = installFetch(
      (params) => {
        const offset = Number(params.get('offset') ?? '0')
        if (params.get('guest_name') === 'Ada') {
          const orders =
            offset === 0
              ? [createOrder({ id: 'ada-1', guest_name: 'Ada Guest 1' })]
              : [createOrder({ id: 'ada-2', guest_name: 'Ada Guest 2' })]
          return ordersResponse(orders, 2, offset)
        }
        return ordersResponse([createOrder()], 1, offset)
      },
      barPayload,
      [{ id: 'table-4', label: '4', is_active: true }],
    )
    const startBound = localDateBound('2026-12-01', false)
    const endBound = localDateBound('2026-12-01', true)

    renderPage()
    await screen.findByText('Recent Guest')

    const search = screen.getByLabelText('Guest name') as HTMLInputElement
    expect(search.type).toBe('search')
    expect(search.placeholder).toBe('Search guest name')
    expect(search.maxLength).toBe(100)
    expect(search.value).toBe('')

    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'served' } })
    fireEvent.change(screen.getByLabelText('From'), { target: { value: '2026-12-01' } })
    fireEvent.change(screen.getByLabelText('To'), { target: { value: '2026-12-01' } })
    fireEvent.change(screen.getByLabelText('Table'), { target: { value: 'table-4' } })
    fireEvent.change(search, { target: { value: '  Ada  ' } })

    await waitFor(() => {
      const last = calls.at(-1)
      expect(last?.params.get('guest_name')).toBe('Ada')
      expect(last?.params.get('status')).toBe('served')
      expect(last?.params.get('table_id')).toBe('table-4')
      expect(last?.params.get('start')).toBe(startBound)
      expect(last?.params.get('end')).toBe(endBound)
      expect(last?.params.get('offset')).toBe('0')
    })
    await screen.findByText('Ada Guest 1')
    expect(screen.queryByText('Recent Guest')).toBeNull()
    expect(screen.getByText('Showing 1 of 2 orders')).toBeTruthy()

    fireEvent.click(screen.getByRole('button', { name: 'Load more' }))
    await waitFor(() => {
      const last = calls.at(-1)
      expect(last?.params.get('guest_name')).toBe('Ada')
      expect(last?.params.get('status')).toBe('served')
      expect(last?.params.get('table_id')).toBe('table-4')
      expect(last?.params.get('start')).toBe(startBound)
      expect(last?.params.get('end')).toBe(endBound)
      expect(last?.params.get('offset')).toBe('1')
    })
    await screen.findByText('Ada Guest 2')

    fireEvent.change(search, { target: { value: 'Grace' } })
    await waitFor(() => {
      const last = calls.at(-1)
      expect(last?.params.get('guest_name')).toBe('Grace')
      expect(last?.params.get('offset')).toBe('0')
    })
    await screen.findByText('Recent Guest')
    expect(screen.queryByText('Ada Guest 1')).toBeNull()
    expect(screen.queryByText('Ada Guest 2')).toBeNull()
  })

  it('omits blank search and shows the search empty message', async () => {
    const { calls } = installFetch((params) => {
      const guestName = params.get('guest_name')
      if (guestName !== null) {
        return ordersResponse([], 0)
      }
      return ordersResponse([createOrder()], 1)
    })

    renderPage()
    await screen.findByText('Recent Guest')

    fireEvent.change(screen.getByLabelText('Guest name'), {
      target: { value: '   ' },
    })
    await waitFor(() => {
      const last = calls.at(-1)
      expect(last?.params.has('guest_name')).toBe(false)
      expect(last?.params.get('offset')).toBe('0')
    })
    await screen.findByText('Recent Guest')

    fireEvent.change(screen.getByLabelText('Guest name'), {
      target: { value: 'Nobody' },
    })
    await waitFor(() => {
      const last = calls.at(-1)
      expect(last?.params.get('guest_name')).toBe('Nobody')
      expect(last?.params.get('offset')).toBe('0')
    })
    await screen.findByText('No orders match this search.')
    expect(screen.getByText('Showing 0 of 0 orders')).toBeTruthy()
    expect(screen.queryByRole('list', { name: 'Orders' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Load more' })).toBeNull()

    fireEvent.change(screen.getByLabelText('Guest name'), { target: { value: '' } })
    await screen.findByText('Recent Guest')
    expect(screen.queryByText('No orders match this search.')).toBeNull()
  })
})
