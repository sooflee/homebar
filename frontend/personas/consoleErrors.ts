// WebKit emits this exact CSP error when axe-core injects a temporary inline <style> during a
// scan under production's `style-src 'self'`. Suppress only this message while axe is running
// so genuine page/guard console errors are still recorded.
export const AXE_STYLE_CSP_MESSAGE =
  "Refused to apply a stylesheet because its hash, its nonce, or 'unsafe-inline' does not appear in the style-src directive of the Content Security Policy."

export function isAxeStyleCspError(text: string): boolean {
  return text.trim() === AXE_STYLE_CSP_MESSAGE
}

export type ConsoleErrorRecorder = {
  errors: string[]
  recordConsole(type: string, text: string): void
  duringAxe<T>(run: () => Promise<T>): Promise<T>
}

export function createConsoleErrorRecorder(): ConsoleErrorRecorder {
  const errors: string[] = []
  let axeDepth = 0
  return {
    errors,
    recordConsole(type, text) {
      if (type !== 'error') {
        return
      }
      if (axeDepth > 0 && isAxeStyleCspError(text)) {
        return
      }
      errors.push(text)
    },
    async duringAxe<T>(run: () => Promise<T>): Promise<T> {
      axeDepth += 1
      try {
        return await run()
      } finally {
        // Let delayed WebKit console events from the scan arrive before re-enabling recording.
        await new Promise((resolve) => setTimeout(resolve, 0))
        axeDepth -= 1
      }
    },
  }
}
