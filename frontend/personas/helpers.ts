/// <reference types="node" />
import fs from 'node:fs'
import path from 'node:path'

import AxeBuilder from '@axe-core/playwright'
import type { Page } from '@playwright/test'

import { createConsoleErrorRecorder, type ConsoleErrorRecorder } from './consoleErrors'

export const ARTIFACT_DIR = process.env.UX_ARTIFACT_DIR || '/tmp/ux-artifacts'

const pageRecorders = new WeakMap<Page, ConsoleErrorRecorder>()

export const MAX_OBSERVATION_CHARS = 1800

export function formatObservation(raw: string, maxChars = MAX_OBSERVATION_CHARS): string {
  const normalized = raw.replace(/\s+/g, ' ').trim()
  const marker = '|| axe:'
  const markerIndex = normalized.indexOf(marker)
  if (markerIndex === -1) {
    return normalized.slice(0, maxChars)
  }
  const digest = normalized.slice(0, markerIndex).trim()
  const tail = normalized.slice(markerIndex)
  if (!digest) {
    return tail
  }
  const budget = Math.max(0, maxChars - tail.length - 1)
  const cappedDigest = digest.slice(0, budget).trimEnd()
  return cappedDigest ? `${cappedDigest} ${tail}` : tail
}

type StepRecord = { action: string; observation: string; ms: number }

type PersonaRecord = {
  persona: string
  description: string
  viewport: { width: number; height: number }
  startedAt: string
  steps: StepRecord[]
  consoleErrors: string[]
  pageErrors: string[]
  screenshots: string[]
}

export type PageDigest = {
  url: string
  title: string
  lang: string
  headings: string[]
  buttons: string[]
  links: string[]
  inputs: string[]
  text: string
  horizontalOverflow: boolean
}

export function personaSession(
  page: Page,
  persona: string,
  description: string,
  project = 'chromium',
) {
  fs.mkdirSync(ARTIFACT_DIR, { recursive: true })
  const name = `${persona}-${project}`
  const recorder = createConsoleErrorRecorder()
  pageRecorders.set(page, recorder)
  const record: PersonaRecord = {
    persona: name,
    description,
    viewport: page.viewportSize() ?? { width: 0, height: 0 },
    startedAt: new Date().toISOString(),
    steps: [],
    consoleErrors: recorder.errors,
    pageErrors: [],
    screenshots: [],
  }
  page.on('console', (msg) => recorder.recordConsole(msg.type(), msg.text()))
  page.on('pageerror', (error) => record.pageErrors.push(String(error)))

  async function step(
    action: string,
    run: () => Promise<string>,
    options?: { failOnError?: boolean },
  ) {
    const started = Date.now()
    let observation = ''
    let failure: unknown
    let failed = false
    try {
      observation = await run()
    } catch (error) {
      failed = true
      failure = error
      observation = `ERROR: ${String(error)}`
    }
    record.steps.push({
      action,
      observation: formatObservation(observation),
      ms: Date.now() - started,
    })
    if (failed && options?.failOnError) {
      throw failure
    }
  }

  async function shot(label: string) {
    const file = `${name}-${label}.png`
    await page.screenshot({ path: path.join(ARTIFACT_DIR, file), fullPage: true })
    record.screenshots.push(file)
  }

  function save() {
    fs.writeFileSync(
      path.join(ARTIFACT_DIR, `persona-${name}.json`),
      JSON.stringify(record, null, 2),
      'utf-8',
    )
  }

  return { record, step, shot, save }
}

export async function pageDigest(page: Page): Promise<PageDigest> {
  return page.evaluate(() => {
    const clean = (value: string | null | undefined) => (value ?? '').replace(/\s+/g, ' ').trim()
    const headings = [...document.querySelectorAll('h1,h2,h3,h4,h5')].map(
      (el) => `${el.tagName.toLowerCase()}: ${clean(el.textContent)}`,
    )
    const buttons = [...document.querySelectorAll('button')].map(
      (el) => `${clean(el.textContent)}${(el as HTMLButtonElement).disabled ? ' [disabled]' : ''}`,
    )
    const links = [...document.querySelectorAll('a')].map(
      (el) => `${clean(el.textContent)} -> ${el.getAttribute('href')}`,
    )
    const inputs = [...document.querySelectorAll('input,textarea,select')].map((el) => {
      const input = el as HTMLInputElement
      return `${el.tagName.toLowerCase()}:${input.id || input.name || '(no name)'} placeholder="${input.placeholder || ''}"`
    })
    return {
      url: location.pathname + location.search,
      title: document.title,
      lang: document.documentElement.lang || '(none)',
      headings,
      buttons,
      links,
      inputs,
      text: clean(document.body.innerText).slice(0, 1500),
      horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth + 1,
    }
  })
}

export async function axeSummary(page: Page): Promise<string> {
  try {
    const analyze = () => new AxeBuilder({ page }).analyze()
    const recorder = pageRecorders.get(page)
    const results = recorder ? await recorder.duringAxe(analyze) : await analyze()
    const important = results.violations.filter((violation) =>
      ['critical', 'serious', 'moderate'].includes(violation.impact ?? ''),
    )
    if (important.length === 0) {
      return 'axe: no critical/serious/moderate violations'
    }
    return (
      'axe: ' +
      important
        .map(
          (violation) =>
            `${violation.impact}:${violation.id}(${violation.nodes.length} node(s)) ${violation.help}`,
        )
        .join(' | ')
    )
  } catch (error) {
    return `axe: ERROR ${String(error)}`
  }
}
