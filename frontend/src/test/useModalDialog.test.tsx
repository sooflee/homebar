import { fireEvent, render, screen } from '@testing-library/react'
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
})
