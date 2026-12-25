import { fireEvent, render, screen } from '@testing-library/react'
import { describe, expect, it } from 'vitest'
import FeedbackForm from '../FeedbackForm'

function setup() {
  render(<FeedbackForm endpoint="/api/feedback" />)
  const trigger = screen.getByRole('button', { name: 'Send feedback' })
  trigger.focus()
  fireEvent.click(trigger)
  const dialog = screen.getByRole('dialog', { name: 'Send feedback' })
  return { trigger, dialog }
}

describe('FeedbackForm dialog keyboard behavior', () => {
  it('moves focus to Close on open and restores focus to trigger on Escape', () => {
    const { trigger, dialog } = setup()
    const close = screen.getByRole('button', { name: 'Close' })
    expect(document.activeElement).toBe(close)

    fireEvent.keyDown(dialog, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.activeElement).toBe(trigger)
  })

  it('traps Tab and Shift+Tab within the dialog', () => {
    const { dialog } = setup()
    const close = screen.getByRole('button', { name: 'Close' })
    const kind = screen.getByLabelText('Type')
    const message = screen.getByLabelText('Message')
    const send = screen.getByRole('button', { name: 'Send' }) as HTMLButtonElement
    expect(send.disabled).toBe(true)

    // Shift+Tab from the first control wraps to the last enabled control.
    close.focus()
    fireEvent.keyDown(close, { key: 'Tab', shiftKey: true })
    expect(document.activeElement).toBe(message)

    // Middle element Tab advances to the next control inside the dialog.
    kind.focus()
    fireEvent.keyDown(kind, { key: 'Tab' })
    expect(document.activeElement).toBe(message)

    // With message entered, Send becomes the last enabled control.
    fireEvent.change(message, { target: { value: 'Nice app' } })
    expect(send.disabled).toBe(false)
    send.focus()
    fireEvent.keyDown(send, { key: 'Tab' })
    expect(document.activeElement).toBe(close)

    // Last -> next wraps to first.
    fireEvent.keyDown(close, { key: 'Tab' })
    expect(document.activeElement).toBe(kind)

    // Event did not escape: dialog still open.
    expect(screen.getByRole('dialog')).toBe(dialog)
  })

  it('still traps Tab and closes on Escape when focus has left the dialog', () => {
    const { trigger } = setup()
    const close = screen.getByRole('button', { name: 'Close' })
    const message = screen.getByLabelText('Message')

    // Simulate a disabled button / overlay click blurring focus to body.
    ;(document.activeElement as HTMLElement).blur()
    expect(document.activeElement).toBe(document.body)

    // Tab from outside lands on the first focusable control in the dialog.
    fireEvent.keyDown(document.body, { key: 'Tab' })
    expect(document.activeElement).toBe(close)

    ;(document.activeElement as HTMLElement).blur()
    fireEvent.keyDown(document.body, { key: 'Tab', shiftKey: true })
    expect(document.activeElement).toBe(message)

    ;(document.activeElement as HTMLElement).blur()
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.activeElement).toBe(trigger)
  })

  it('restores focus to the trigger when the Close button closes the dialog', () => {
    const { trigger } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.activeElement).toBe(trigger)
  })

  it('restores focus to the trigger when opened by pointer without focusing the trigger', () => {
    render(<FeedbackForm endpoint="/api/feedback" />)
    const trigger = screen.getByRole('button', { name: 'Send feedback' })
    // No trigger.focus(): jsdom click does not focus, mirroring WebKit/Safari taps.
    fireEvent.click(trigger)
    const dialog = screen.getByRole('dialog', { name: 'Send feedback' })
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Close' }))

    fireEvent.keyDown(dialog, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.activeElement).toBe(trigger)
  })
})
