import type { Page } from '@playwright/test'
import { describe, expect, it } from 'vitest'

import { personaSession } from '../../personas/helpers'

function fakePage(): Page {
  return {
    viewportSize: () => ({ width: 390, height: 844 }),
    on: () => {},
  } as unknown as Page
}

describe('personaSession step', () => {
  it('personaSession step records and rethrows when failOnError is set', async () => {
    const s = personaSession(fakePage(), 'persona-session-test', 'strict step', 'chromium')
    const failure = new Error('not loaded')
    await expect(
      s.step(
        'assert',
        async () => {
          throw failure
        },
        { failOnError: true },
      ),
    ).rejects.toBe(failure)
    expect(s.record.steps).toHaveLength(1)
    expect(s.record.steps[0].action).toBe('assert')
    expect(s.record.steps[0].observation).toContain('ERROR:')
    expect(s.record.steps[0].observation).toContain('not loaded')
    expect(typeof s.record.steps[0].ms).toBe('number')
  })

  it('personaSession step keeps non-strict steps observation-only', async () => {
    const s = personaSession(fakePage(), 'persona-session-test', 'lenient step', 'chromium')
    await expect(
      s.step('assert', async () => {
        throw new Error('not loaded')
      }),
    ).resolves.toBeUndefined()
    expect(s.record.steps).toHaveLength(1)
    expect(s.record.steps[0].observation).toContain('ERROR:')
    expect(s.record.steps[0].observation).toContain('not loaded')
  })
})
