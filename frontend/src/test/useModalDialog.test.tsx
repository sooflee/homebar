import { fireEvent, render, screen } from '@testing-library/react'
import { useRef, useState } from 'react'
import { describe, expect, it, vi } from 'vitest'
import { useModalDialog } from '../useModalDialog'

function EmptyDialog({ open, onClose }: { open: boolean; onClose: () => void }) {
  const ref = useModalDialog(open, onClose)
  if (!open) return null
  return (
    <div ref={ref} role="dialog" aria-modal="true" tabIndex={-1}>
      <p>No controls</p>
    </div>
  )
}

function TriggerDialog() {
  const [open, setOpen] = useState(false)
  const triggerRef = useRef<HTMLButtonElement | null>(null)
  const dialogRef = useModalDialog(open, () => setOpen(false), triggerRef)
  return (
    <>
      <button ref={triggerRef} type="button" onClick={() => setOpen(true)}>
        Open dialog
      </button>
      {open && (
        <div ref={dialogRef} role="dialog" aria-modal="true" tabIndex={-1}>
          <button type="button" onClick={() => setOpen(false)}>
            Close
          </button>
        </div>
      )}
    </>
  )
}

describe('useModalDialog fallbacks', () => {
  it('focuses the dialog container when it has no focusable controls and keeps Tab inside', () => {
    const onClose = vi.fn()
    render(<EmptyDialog open onClose={onClose} />)
    const dialog = screen.getByRole('dialog')
    expect(document.activeElement).toBe(dialog)

    dialog.blur()
    fireEvent.keyDown(document.body, { key: 'Tab' })
    expect(document.activeElement).toBe(dialog)
    expect(onClose).not.toHaveBeenCalled()
  })

  it('restores focus to the trigger ref when opened by pointer without focusing the trigger', () => {
    render(<TriggerDialog />)
    const trigger = screen.getByRole('button', { name: 'Open dialog' })
    // jsdom does not focus buttons on click, mirroring WebKit/Safari pointer/tap activation.
    fireEvent.click(trigger)
    const dialog = screen.getByRole('dialog')
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Close' }))

    fireEvent.keyDown(dialog, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.activeElement).toBe(trigger)
  })

  it('restores focus to the trigger ref rather than a previously focused element', () => {
    render(<TriggerDialog />)
    const other = document.createElement('button')
    other.textContent = 'Other'
    document.body.appendChild(other)
    other.focus()
    expect(document.activeElement).toBe(other)

    const trigger = screen.getByRole('button', { name: 'Open dialog' })
    fireEvent.click(trigger)
    const dialog = screen.getByRole('dialog')
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Close' }))

    fireEvent.keyDown(dialog, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(document.activeElement).toBe(trigger)
    other.remove()
  })
})
