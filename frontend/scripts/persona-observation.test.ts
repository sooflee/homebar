// @vitest-environment node
import fs from 'node:fs'
import os from 'node:os'
import path from 'node:path'

import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'

vi.mock('@axe-core/playwright', () => ({ default: class FakeAxeBuilder {} }))

const tempDir = fs.mkdtempSync(path.join(os.tmpdir(), 'persona-observation-'))

function fakePage() {
  return {
    on: vi.fn(),
    viewportSize: () => ({ width: 390, height: 844 }),
  }
}

let helpers: typeof import('../personas/helpers')

beforeAll(async () => {
  process.env.UX_ARTIFACT_DIR = tempDir
  helpers = await import('../personas/helpers')
})

afterAll(() => {
  fs.rmSync(tempDir, { recursive: true, force: true })
})

async function recordObservation(raw: string): Promise<string> {
  const session = helpers.personaSession(fakePage() as never, 'test', 'test')
  await session.step('observe', async () => raw)
  return session.record.steps[0].observation
}

describe('personaSession observations', () => {
  it('exports the 1,800-character observation budget', () => {
    expect(helpers.MAX_OBSERVATION_CHARS).toBe(1800)
    expect(typeof helpers.formatObservation).toBe('function')
  })

  it('preserves the full axe verdict when a dense page digest exceeds 1,800 chars', async () => {
    const digest = JSON.stringify({ text: 'x'.repeat(2000) })
    const axe = 'axe: no critical/serious/moderate violations'

    const observation = await recordObservation(`${digest} || ${axe}`)

    expect(observation.endsWith(`|| ${axe}`)).toBe(true)
    expect(observation.length).toBeLessThanOrEqual(1800)
  })

  it('preserves full axe violation details on dense pages', async () => {
    const digest = JSON.stringify({ text: 'y'.repeat(1900) })
    const axe =
      'axe: critical:color-contrast(3 node(s)) Help | serious:label(1 node(s)) Fix'

    const observation = await recordObservation(`${digest} || ${axe}`)

    expect(observation).toContain('critical:color-contrast(3 node(s)) Help')
    expect(observation).toContain('serious:label(1 node(s)) Fix')
    expect(observation.endsWith(`|| ${axe}`)).toBe(true)
  })

  it('preserves multiple axe summaries in one observation', async () => {
    const firstDigest = JSON.stringify({ text: 'a'.repeat(1900) })
    const secondDigest = JSON.stringify({ text: 'b'.repeat(1900) })
    const firstAxe = 'axe: critical:color-contrast(2 node(s)) Contrast'
    const secondAxe = 'axe: no critical/serious/moderate violations'

    const observation = await recordObservation(
      `${firstDigest} || ${firstAxe} || orders: ${secondDigest} || ${secondAxe}`,
    )

    expect(observation).toContain(`|| ${firstAxe}`)
    expect(observation.endsWith(`|| ${secondAxe}`)).toBe(true)
  })

  it('caps digest-only observations at 1,800 chars', async () => {
    const raw = 'a '.repeat(1300)
    const normalized = raw.replace(/\s+/g, ' ').trim()

    const observation = await recordObservation(raw)

    expect(observation).toBe(normalized.slice(0, 1800))
    expect(observation.length).toBe(1800)
  })

  it('keeps short observations unchanged', async () => {
    const raw =
      '{"url":"/staff/menu",  "title":"Menu"}\n\n || axe: no critical/serious/moderate violations'

    const observation = await recordObservation(raw)

    expect(observation).toBe(
      '{"url":"/staff/menu", "title":"Menu"} || axe: no critical/serious/moderate violations',
    )
  })
})
