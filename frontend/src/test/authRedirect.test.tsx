import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { adminLoginPath, safeAdminNext } from '../adminLoginRedirect'
import HostAuthForm from '../HostAuthForm'
import AdminOrdersPage from '../pages/AdminOrdersPage'
import AdminPage from '../pages/AdminPage'
import AdminSettingsPage from '../pages/AdminSettingsPage'
import AdminShiftCodesPage from '../pages/AdminShiftCodesPage'

function LocationView() {
  const location = useLocation()
  return <p>{location.pathname + location.search}</p>
}

function loginOk() {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({}),
    }),
  )
}

function unauthorized() {
  vi.stubGlobal(
    'fetch',
    vi.fn().mockResolvedValue({
      ok: false,
      status: 401,
      json: async () => ({ detail: 'Not authenticated' }),
    }),
  )
}

function renderLogin(initialEntry: string, mode: 'login' | 'signup' = 'login') {
  return render(
    <MemoryRouter initialEntries={[initialEntry]}>
      <Routes>
        <Route path="/login" element={<HostAuthForm mode={mode} />} />
        <Route path="/signup" element={<HostAuthForm mode={mode} />} />
        <Route path="*" element={<LocationView />} />
      </Routes>
    </MemoryRouter>,
  )
}

function submitLogin() {
  fireEvent.change(screen.getByLabelText('Email'), {
    target: { value: 'host@example.com' },
  })
  fireEvent.change(screen.getByLabelText('Password'), {
    target: { value: 'password123' },
  })
  fireEvent.click(screen.getByRole('button', { name: 'Log in' }))
}

describe('adminLoginRedirect', () => {
  it('safeAdminNext allows only bounded same-origin admin paths', () => {
    expect(safeAdminNext('/admin')).toBe('/admin')
    expect(safeAdminNext('/admin/settings')).toBe('/admin/settings')
    expect(safeAdminNext('/admin/orders')).toBe('/admin/orders')
    expect(safeAdminNext('/admin/shift-codes')).toBe('/admin/shift-codes')

    for (const rejected of [
      'https://evil.example',
      '//evil.example/admin',
      '/admin/../login',
      '/admin/%2e%2e/login',
      '/admin\\evil',
      '/admin?x=1',
      '/admin#x',
      '/login',
      '/staff/menu',
      '',
      `/admin/${'a'.repeat(200)}`,
      null,
      undefined,
    ]) {
      expect(safeAdminNext(rejected)).toBeNull()
    }
  })

  it('adminLoginPath omits next for the admin home and non-admin paths', () => {
    expect(adminLoginPath('/admin')).toBe('/login')
    expect(adminLoginPath('/admin/shift-codes')).toBe('/login?next=%2Fadmin%2Fshift-codes')
    expect(adminLoginPath('/b/demo-bar')).toBe('/login')
  })
})

describe('HostAuthForm navigation', () => {
  it.each([
    ['/login', 'login'],
    ['/signup', 'signup'],
  ] as const)('%s links back to Opentap', (entry, mode) => {
    renderLogin(entry, mode)

    const link = screen.getByRole('link', { name: 'Back to Opentap' })
    expect(link.getAttribute('href')).toBe('/')
  })
})

describe('HostAuthForm login redirect', () => {
  it('HostAuthForm shows a continue hint and returns to the requested admin page after login', async () => {
    loginOk()
    renderLogin('/login?next=%2Fadmin%2Fshift-codes')

    expect(screen.getByRole('heading', { name: 'Log in' })).toBeTruthy()
    expect(screen.getByText('Log in to continue')).toBeTruthy()

    submitLogin()
    await waitFor(() => {
      expect(screen.getByText('/admin/shift-codes')).toBeTruthy()
    })
  })

  it('HostAuthForm ignores an unsafe next path and falls back to /admin', async () => {
    loginOk()
    renderLogin('/login?next=https%3A%2F%2Fevil.example')

    expect(screen.getByRole('heading', { name: 'Log in' })).toBeTruthy()
    expect(screen.queryByText('Log in to continue')).toBeNull()

    submitLogin()
    await waitFor(() => {
      expect(screen.getByText('/admin')).toBeTruthy()
    })
  })

  it('does not show the hint for the default admin home or on signup', () => {
    renderLogin('/login?next=%2Fadmin')
    expect(screen.queryByText('Log in to continue')).toBeNull()
  })

  it('signup ignores a valid next path and lands on /admin', async () => {
    loginOk()
    renderLogin('/signup?next=%2Fadmin%2Fshift-codes', 'signup')

    expect(screen.queryByText('Log in to continue')).toBeNull()
    fireEvent.change(screen.getByLabelText('Email'), {
      target: { value: 'host@example.com' },
    })
    fireEvent.change(screen.getByLabelText('Password'), {
      target: { value: 'password123' },
    })
    fireEvent.change(screen.getByLabelText('Restaurant name'), {
      target: { value: 'Test Bar' },
    })
    fireEvent.change(screen.getByLabelText('Slug'), {
      target: { value: 'test-bar' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create restaurant' }))
    await waitFor(() => {
      expect(screen.getByText('/admin')).toBeTruthy()
    })
  })
  it('trims leading and trailing whitespace from the signup slug', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ({}),
    })
    vi.stubGlobal('fetch', fetchMock)
    renderLogin('/signup', 'signup')

    fireEvent.change(screen.getByLabelText('Email'), {
      target: { value: 'host@example.com' },
    })
    fireEvent.change(screen.getByLabelText('Password'), {
      target: { value: 'password123' },
    })
    fireEvent.change(screen.getByLabelText('Restaurant name'), {
      target: { value: 'Test Bar' },
    })
    fireEvent.change(screen.getByLabelText('Slug'), {
      target: { value: '  test-bar  ' },
    })
    fireEvent.click(screen.getByRole('button', { name: 'Create restaurant' }))

    await waitFor(() => {
      expect(screen.getByText('/admin')).toBeTruthy()
    })
    const signupCall = fetchMock.mock.calls.find(
      ([url]) => url === '/api/auth/signup',
    )
    if (!signupCall) throw new Error('Expected a signup request')
    const body = JSON.parse((signupCall[1] as RequestInit).body as string) as { slug: string }
    expect(body.slug).toBe('test-bar')
  })
})

describe('signed-out admin pages redirect to login with their current admin path', () => {
  const cases = [
    ['/admin', AdminPage, '/login'],
    ['/admin/settings', AdminSettingsPage, '/login?next=%2Fadmin%2Fsettings'],
    ['/admin/orders', AdminOrdersPage, '/login?next=%2Fadmin%2Forders'],
    ['/admin/shift-codes', AdminShiftCodesPage, '/login?next=%2Fadmin%2Fshift-codes'],
  ] as const

  for (const [pathname, Page, expected] of cases) {
    it(`${pathname} redirects to ${expected}`, async () => {
      unauthorized()
      render(
        <MemoryRouter initialEntries={[pathname]}>
          <Routes>
            <Route path={pathname} element={<Page />} />
            <Route path="/login" element={<LocationView />} />
          </Routes>
        </MemoryRouter>,
      )
      await waitFor(() => {
        expect(screen.getByText(expected)).toBeTruthy()
      })
    })
  }
})
