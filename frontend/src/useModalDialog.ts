import { useEffect, useRef } from 'react'
import type { RefObject } from 'react'

const FOCUSABLE_SELECTOR =
  'a[href], button, input, select, textarea, [tabindex]'

function isHidden(element: HTMLElement): boolean {
  if (element.closest('[hidden]')) return true
  for (let node: HTMLElement | null = element; node; node = node.parentElement) {
    const style = window.getComputedStyle(node)
    if (style.display === 'none' || style.visibility === 'hidden') return true
  }
  return false
}

function getFocusables(dialog: HTMLElement): HTMLElement[] {
  return Array.from(dialog.querySelectorAll<HTMLElement>(FOCUSABLE_SELECTOR)).filter(
    (element) =>
      !(element as HTMLButtonElement).disabled &&
      element.getAttribute('aria-hidden') !== 'true' &&
      element.getAttribute('tabindex') !== '-1' &&
      !element.closest('[aria-hidden="true"]') &&
      !isHidden(element),
  )
}

/**
 * Shared keyboard/focus contract for custom modal dialogs: move focus into the dialog on
 * open, trap Tab/Shift+Tab, close on Escape, and restore focus to the trigger on close.
 *
 * Pass `triggerRef` for the control that opens the dialog. WebKit/Safari do not focus
 * buttons on pointer/tap activation, so `document.activeElement` is `document.body` and
 * cannot be used to restore focus; the explicit trigger ref wins over `document.activeElement`.
 * Without a trigger ref, the hook falls back to the previously focused element (never
 * `document.body` or `document.documentElement`).
 */
export function useModalDialog(
  open: boolean,
  onClose: () => void,
  triggerRef?: RefObject<HTMLElement | null>,
): RefObject<HTMLDivElement | null> {
  const dialogRef = useRef<HTMLDivElement | null>(null)
  const onCloseRef = useRef(onClose)
  useEffect(() => {
    onCloseRef.current = onClose
  })

  useEffect(() => {
    if (!open) return
    const dialog = dialogRef.current
    if (!dialog) return

    const active = document.activeElement
    const fallback =
      active instanceof HTMLElement &&
      active !== document.body &&
      active !== document.documentElement
        ? active
        : null
    const restoreTarget = triggerRef?.current ?? fallback

    const focusables = getFocusables(dialog)
    ;(focusables[0] ?? dialog).focus()

    function handleKeyDown(event: KeyboardEvent) {
      if (event.key === 'Escape') {
        event.preventDefault()
        onCloseRef.current()
        return
      }
      if (event.key !== 'Tab') return
      event.preventDefault()
      const currentFocusables = getFocusables(dialog!)
      if (currentFocusables.length === 0) {
        dialog!.focus()
        return
      }
      const active = document.activeElement
      const index = currentFocusables.indexOf(active as HTMLElement)
      let nextIndex: number
      if (index === -1) {
        nextIndex = event.shiftKey ? currentFocusables.length - 1 : 0
      } else if (event.shiftKey) {
        nextIndex = (index - 1 + currentFocusables.length) % currentFocusables.length
      } else {
        nextIndex = (index + 1) % currentFocusables.length
      }
      currentFocusables[nextIndex].focus()
    }

    document.addEventListener('keydown', handleKeyDown)
    return () => {
      document.removeEventListener('keydown', handleKeyDown)
      if (
        restoreTarget &&
        restoreTarget.isConnected &&
        !(restoreTarget as HTMLButtonElement).disabled
      ) {
        restoreTarget.focus()
      }
    }
  }, [open, triggerRef])

  return dialogRef
}
