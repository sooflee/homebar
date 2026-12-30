import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import NotFoundPage from '../pages/NotFoundPage'

describe('NotFoundPage', () => {
  it('renders recovery links to menu, host login, and staff entry', () => {
    render(
      <MemoryRouter initialEntries={['/tables']}>
        <NotFoundPage />
      </MemoryRouter>,
    )

    expect(screen.getByRole('heading', { level: 1, name: 'Page not found' })).toBeTruthy()
    const nav = screen.getByRole('navigation', { name: 'Recovery links' })
    const menu = screen.getByRole('link', { name: 'Open a menu' })
    const login = screen.getByRole('link', { name: 'Host log in' })
    const staff = screen.getByRole('link', { name: 'Staff entry' })
    expect(menu.getAttribute('href')).toBe('/')
    expect(login.getAttribute('href')).toBe('/login')
    expect(staff.getAttribute('href')).toBe('/staff')
    expect(nav.contains(menu)).toBe(true)
    expect(nav.contains(login)).toBe(true)
    expect(nav.contains(staff)).toBe(true)
  })
})
