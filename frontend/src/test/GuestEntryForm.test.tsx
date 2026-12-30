import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { describe, expect, it } from 'vitest'
import GuestEntryForm, { entryPath } from '../GuestEntryForm'

function LocationProbe() {
  const location = useLocation()
  return <p data-testid="location">{location.pathname}</p>
}

function renderForm(initialValue?: string) {
  return render(
    <MemoryRouter initialEntries={['/b/does-not-exist']}>
      <Routes>
        <Route
          path="/b/does-not-exist"
          element={<GuestEntryForm initialValue={initialValue} />}
        />
        <Route path="/b/:slug" element={<LocationProbe />} />
        <Route path="/t/:qrToken" element={<LocationProbe />} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('GuestEntryForm', () => {
  it('normalizes links with entryPath', () => {
    expect(entryPath('demo-bar')).toBe('/b/demo-bar')
    expect(entryPath(' /b/demo-bar ')).toBe('/b/demo-bar')
    expect(entryPath('https://host/b/demo-bar/?x=1#top')).toBe('/b/demo-bar')
    expect(entryPath('/t/demo-table-token')).toBe('/t/demo-table-token')
    expect(entryPath('https://host/t/demo-table-token?x=1')).toBe('/t/demo-table-token')
    expect(entryPath('https://')).toBe('')
    expect(entryPath('   ')).toBe('')
    expect(entryPath('/t/')).toBe('')
  })

  it('prefills the attempted link and navigates on submit', () => {
    renderForm('/b/does-not-exist')
    const input = screen.getByLabelText('Restaurant link or slug') as HTMLInputElement
    expect(input.value).toBe('/b/does-not-exist')

    fireEvent.change(input, { target: { value: 'demo-bar' } })
    fireEvent.click(screen.getByRole('button', { name: 'Open menu' }))

    expect(screen.getByTestId('location').textContent).toBe('/b/demo-bar')
  })

  it('disables submit for empty input', () => {
    renderForm()
    const button = screen.getByRole('button', { name: 'Open menu' }) as HTMLButtonElement
    expect(button.disabled).toBe(true)

    const input = screen.getByLabelText('Restaurant link or slug')
    fireEvent.change(input, { target: { value: '   ' } })
    expect(button.disabled).toBe(true)

    fireEvent.change(input, { target: { value: 'demo-bar' } })
    expect(button.disabled).toBe(false)

    cleanup()
  })
})
