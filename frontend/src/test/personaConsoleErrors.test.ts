import { describe, expect, it } from 'vitest'

import {
  AXE_STYLE_CSP_MESSAGE,
  createConsoleErrorRecorder,
  isAxeStyleCspError,
} from '../../personas/consoleErrors'

describe('persona console error recorder', () => {
  it('records console errors and ignores non-error messages', () => {
    const recorder = createConsoleErrorRecorder()
    recorder.recordConsole('error', 'boom')
    recorder.recordConsole('warning', 'careful')
    recorder.recordConsole('log', 'hello')
    expect(recorder.errors).toEqual(['boom'])
  })

  it('matches only the exact axe stylesheet CSP message', () => {
    expect(isAxeStyleCspError(AXE_STYLE_CSP_MESSAGE)).toBe(true)
    expect(isAxeStyleCspError(`  ${AXE_STYLE_CSP_MESSAGE}\n`)).toBe(true)
    expect(isAxeStyleCspError(`${AXE_STYLE_CSP_MESSAGE} extra`)).toBe(false)
    expect(
      isAxeStyleCspError(
        "Refused to apply inline style because it violates the following Content Security Policy directive: \"style-src 'self'\".",
      ),
    ).toBe(false)
  })

  it('suppresses the exact CSP stylesheet message during an axe scan', async () => {
    const recorder = createConsoleErrorRecorder()
    const result = await recorder.duringAxe(async () => {
      recorder.recordConsole('error', AXE_STYLE_CSP_MESSAGE)
      recorder.recordConsole('error', ` ${AXE_STYLE_CSP_MESSAGE}\n`)
      return 'axe-summary'
    })
    expect(result).toBe('axe-summary')
    expect(recorder.errors).toEqual([])
  })

  it('keeps recording other console errors during an axe scan', async () => {
    const recorder = createConsoleErrorRecorder()
    const guardError = 'Failed to load resource: the server responded with a status of 401'
    const chromiumCsp =
      "Refused to apply inline style because it violates the following Content Security Policy directive: \"style-src 'self'\"."
    await recorder.duringAxe(async () => {
      recorder.recordConsole('error', guardError)
      recorder.recordConsole('error', chromiumCsp)
    })
    expect(recorder.errors).toEqual([guardError, chromiumCsp])
  })

  it('records the same CSP message outside an axe scan', () => {
    const recorder = createConsoleErrorRecorder()
    recorder.recordConsole('error', AXE_STYLE_CSP_MESSAGE)
    expect(recorder.errors).toEqual([AXE_STYLE_CSP_MESSAGE])
  })

  it('covers delayed console events from the axe scan', async () => {
    const recorder = createConsoleErrorRecorder()
    await recorder.duringAxe(async () => {
      setTimeout(() => recorder.recordConsole('error', AXE_STYLE_CSP_MESSAGE), 0)
    })
    expect(recorder.errors).toEqual([])
    recorder.recordConsole('error', AXE_STYLE_CSP_MESSAGE)
    expect(recorder.errors).toEqual([AXE_STYLE_CSP_MESSAGE])
  })

  it('restores recording when an axe scan throws', async () => {
    const recorder = createConsoleErrorRecorder()
    const failure = new Error('axe failed')
    await expect(
      recorder.duringAxe(async () => {
        throw failure
      }),
    ).rejects.toBe(failure)
    recorder.recordConsole('error', AXE_STYLE_CSP_MESSAGE)
    expect(recorder.errors).toEqual([AXE_STYLE_CSP_MESSAGE])
  })

  it('keeps suppression across nested axe scans', async () => {
    const recorder = createConsoleErrorRecorder()
    await recorder.duringAxe(async () => {
      await recorder.duringAxe(async () => {
        recorder.recordConsole('error', AXE_STYLE_CSP_MESSAGE)
      })
      recorder.recordConsole('error', AXE_STYLE_CSP_MESSAGE)
    })
    expect(recorder.errors).toEqual([])
    recorder.recordConsole('error', AXE_STYLE_CSP_MESSAGE)
    expect(recorder.errors).toEqual([AXE_STYLE_CSP_MESSAGE])
  })
})
