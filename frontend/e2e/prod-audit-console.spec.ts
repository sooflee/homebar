import { expect, test } from '@playwright/test'

import { axeSummary, personaSession } from '../personas/helpers'
import { screenshot } from './helpers'

const WEBKIT_STYLE_CSP_MESSAGE =
  "Refused to apply a stylesheet because its hash, its nonce, or 'unsafe-inline' does not appear in the style-src directive of the Content Security Policy."

test('persona axe summary ignores axe CSP noise but records genuine console errors', async ({
  page,
}) => {
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add Negroni' })).toBeVisible()
  const s = personaSession(
    page,
    'e2e-axe-console',
    'Axe scan under a strict CSP should not attribute its injected style noise to the page.',
    'chromium',
  )

  const axeRun = axeSummary(page)
  await page.evaluate((message) => {
    console.error(message)
  }, WEBKIT_STYLE_CSP_MESSAGE)
  const summary = await axeRun
  expect(summary).toMatch(/^axe: /)
  expect(s.record.consoleErrors).not.toContain(WEBKIT_STYLE_CSP_MESSAGE)

  await page.evaluate(() => console.error('genuine page console error'))
  await expect.poll(() => s.record.consoleErrors).toContain('genuine page console error')
  await screenshot(page, 'prod-audit-console.png')
})
