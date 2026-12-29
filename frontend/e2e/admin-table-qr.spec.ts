import fs from 'node:fs'

import AxeBuilder from '@axe-core/playwright'
import { expect, test, type BrowserContext, type Page } from '@playwright/test'

import { screenshot } from './helpers'

const PNG_SIGNATURE = Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a])

async function expectNoSeriousAxeViolations(page: Page, surface: string): Promise<void> {
  const results = await new AxeBuilder({ page }).analyze()
  const blocking = results.violations.filter(
    (violation) => violation.impact === 'critical' || violation.impact === 'serious',
  )
  const details = blocking
    .map((violation) => {
      const targets = violation.nodes.map((node) => node.target.join(' ')).join(', ')
      return `${violation.impact}:${violation.id} — ${violation.help} (${targets})`
    })
    .join('\n')
  expect(
    blocking,
    `${surface} has critical/serious axe violations:\n${details}`,
  ).toEqual([])
}

async function signInAsDemoAdmin(context: BrowserContext): Promise<void> {
  const response = await context.request.post('/api/auth/login', {
    data: { email: 'demo@example.com', password: 'demo-password' },
  })
  expect(response.status()).toBe(200)
}

test('admin previews, downloads, and prints a table QR code', async ({
  context,
  page,
}) => {
  await signInAsDemoAdmin(context)
  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()

  const navLink = page
    .getByRole('navigation', { name: 'Admin sections' })
    .getByRole('link', { name: 'Table QR codes' })
  await expect(navLink).toHaveAttribute('href', '/admin/tables/qr')
  await navLink.click()

  await expect(page).toHaveURL(/\/admin\/tables\/qr$/)
  await expect(page.getByRole('heading', { name: 'Table QR codes' })).toBeVisible()
  await expect(page).toHaveTitle('Table QR codes — Opentap')

  const tableFour = page.getByRole('radio', { name: 'Table 4' })
  await expect(tableFour).toBeChecked()
  const qr = page.getByRole('img', { name: 'QR code for table 4' })
  await expect(qr).toBeVisible()
  await expect
    .poll(() =>
      qr.evaluate((image: HTMLImageElement) =>
        image.complete ? image.naturalWidth : 0,
      ),
    )
    .toBeGreaterThan(0)
  await expect(page.getByText(/\/t\/demo-table-token$/)).toBeVisible()
  await expect(page.getByRole('link', { name: 'Back to admin' })).toHaveAttribute(
    'href',
    '/admin',
  )

  const svgLink = page.getByRole('link', {
    name: 'Download SVG QR code for table 4',
  })
  await expect(svgLink).toHaveAttribute(
    'href',
    '/api/admin/tables/table-demo-4/qr?format=svg&download=1',
  )
  const pngLink = page.getByRole('link', {
    name: 'Download PNG QR code for table 4',
  })
  await expect(pngLink).toHaveAttribute(
    'href',
    '/api/admin/tables/table-demo-4/qr?format=png&download=1',
  )
  const printButton = page.getByRole('button', {
    name: 'Print card for table 4',
  })
  await expect(printButton).toBeVisible()
  await expectNoSeriousAxeViolations(page, 'admin table QR page')
  await screenshot(page, 'admin-table-qr-mobile.png')

  const [svgDownload] = await Promise.all([
    page.waitForEvent('download'),
    svgLink.click(),
  ])
  expect(svgDownload.suggestedFilename()).toBe('table-4-qr.svg')
  const svgPath = await svgDownload.path()
  expect(svgPath).not.toBeNull()
  const svgText = fs.readFileSync(svgPath as string, 'utf8')
  expect(svgText).toContain('<svg')
  expect(svgText).toContain('QR code for table 4')
  expect(svgText).not.toContain('guest_token')
  expect(svgText).not.toContain('demo@example.com')

  const [pngDownload] = await Promise.all([
    page.waitForEvent('download'),
    pngLink.click(),
  ])
  expect(pngDownload.suggestedFilename()).toBe('table-4-qr.png')
  const pngPath = await pngDownload.path()
  expect(pngPath).not.toBeNull()
  const pngBytes = fs.readFileSync(pngPath as string)
  expect(pngBytes.subarray(0, 8).equals(PNG_SIGNATURE)).toBe(true)

  await page.evaluate(() => {
    const state = window as unknown as { __printCalls?: number }
    state.__printCalls = 0
    window.print = () => {
      state.__printCalls = (state.__printCalls ?? 0) + 1
    }
  })
  await printButton.click()
  expect(
    await page.evaluate(
      () => (window as unknown as { __printCalls?: number }).__printCalls,
    ),
  ).toBe(1)

  await page.emulateMedia({ media: 'print' })
  await expect(page.locator('.table-qr-card')).toBeVisible()
  await expect(page.locator('.table-qr-controls')).toBeHidden()
  await expect(page.locator('.table-qr-selector')).toBeHidden()
  await screenshot(page, 'admin-table-qr-print.png')
  await page.emulateMedia({ media: 'screen' })

  await page.setViewportSize({ width: 1440, height: 900 })
  await expect(page.locator('.table-qr-card')).toBeVisible()
  const fits = await page.evaluate(
    () => document.documentElement.scrollWidth <= window.innerWidth,
  )
  expect(fits).toBe(true)
  await screenshot(page, 'admin-table-qr-desktop.png')
  await page.setViewportSize({ width: 390, height: 844 })

  const inactiveRadio = page.getByRole('radio', { name: 'Table 12 (inactive)' })
  await inactiveRadio.click()
  await expect(
    page.getByText('Table 12 is inactive — reactivate it to generate a QR code.'),
  ).toBeVisible()
  await expect(page.getByRole('img', { name: 'QR code for table 12' })).toHaveCount(0)
  await expect(
    page.getByRole('link', { name: /Download .* QR code for table 12/ }),
  ).toHaveCount(0)
  await expectNoSeriousAxeViolations(page, 'admin table QR inactive state')
  await screenshot(page, 'admin-table-qr-inactive.png')

  // The inactive table's public URL still resolves to a clear unavailable state.
  const unavailable = await context.request.get('/api/bars/_tables/demo-table-inactive-token')
  expect(unavailable.status()).toBe(410)
  expect(await unavailable.json()).toEqual({ detail: 'Table is unavailable' })
})
