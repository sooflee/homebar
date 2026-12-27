import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import StaffLoginPage from '../pages/StaffLoginPage'

function renderPage() {
  render(
    <MemoryRouter>
      <StaffLoginPage />
    </MemoryRouter>,
  )
  fireEvent.change(screen.getByLabelText('Shift code'), { target: { value: 'ABCD-1234' } })
  fireEvent.click(screen.getByRole('button', { name: 'Start shift' }))
}

function stubFetchResult(result: Response | Error) {
  const fetchMock =
    result instanceof Error ? vi.fn().mockRejectedValue(result) : vi.fn().mockResolvedValue(result)
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('StaffLoginPage navigation', () => {
  it('links back to Homebar', () => {
    render(
      <MemoryRouter>
        <StaffLoginPage />
      </MemoryRouter>,
    )

    const link = screen.getByRole('link', { name: 'Back to Homebar' })
    expect(link.getAttribute('href')).toBe('/')
  })

  it('links to host log in', () => {
    render(
      <MemoryRouter>
        <StaffLoginPage />
      </MemoryRouter>,
    )

    const link = screen.getByRole('link', { name: 'Host log in' })
    expect(link.getAttribute('href')).toBe('/login')
  })
})

describe('StaffLoginPage error handling', () => {
  it('shows the server detail for a 429 rate limit', async () => {
    stubFetchResult(
      new Response(JSON.stringify({ detail: 'Too many requests' }), { status: 429 }),
    )
    renderPage()

    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toBe('Too many requests'),
    )
    expect((screen.getByLabelText('Shift code') as HTMLInputElement).value).toBe('ABCD-1234')
    expect((screen.getByRole('button', { name: 'Start shift' }) as HTMLButtonElement).disabled).toBe(
      false,
    )
  })

  it('shows the server detail for a 500 server error', async () => {
    stubFetchResult(
      new Response(JSON.stringify({ detail: 'SESSION_SECRET is not configured' }), {
        status: 500,
      }),
    )
    renderPage()

    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toBe('SESSION_SECRET is not configured'),
    )
  })

  it('keeps invalid-or-expired copy for 401', async () => {
    stubFetchResult(
      new Response(JSON.stringify({ detail: 'Invalid shift code' }), { status: 401 }),
    )
    renderPage()

    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toBe('Invalid or expired code'),
    )
  })

  it('keeps the network message when fetch rejects', async () => {
    stubFetchResult(new Error('network down'))
    renderPage()

    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toBe('Could not reach the server. Try again.'),
    )
  })

  it('shows a generic server error for a non-JSON response', async () => {
    stubFetchResult(new Response('Bad gateway', { status: 502 }))
    renderPage()

    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toBe('Could not sign in. Try again.'),
    )
  })

  it.each([
    ['detail is not a string', { detail: ['nope'] }],
    ['detail is missing', {}],
    ['detail is empty', { detail: '' }],
  ])('shows a generic server error when %s', async (_label, body) => {
    stubFetchResult(new Response(JSON.stringify(body), { status: 500 }))
    renderPage()

    await waitFor(() =>
      expect(screen.getByRole('alert').textContent).toBe('Could not sign in. Try again.'),
    )
  })
})
