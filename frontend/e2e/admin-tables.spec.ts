import fs from 'node:fs'

import AxeBuilder from '@axe-core/playwright'
import { expect, test, type Page } from '@playwright/test'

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

test('admin manages tables and table QR codes on mobile and desktop', async ({
  context,
  page,
}) => {
  const suffix = `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`
  const barName = `Tables Bar ${suffix}`
  const signup = await context.request.post('/api/auth/signup', {
    data: {
      email: `tables-admin-${suffix}@example.com`,
      password: 'password123',
      bar_name: barName,
      slug: `tables-admin-${suffix}`,
    },
  })
  expect(signup.status()).toBe(201)
  await page.addInitScript(() => {
    const tracker = window as Window & { __printCalls?: number }
    tracker.__printCalls = 0
    window.print = () => {
      tracker.__printCalls = (tracker.__printCalls ?? 0) + 1
    }
  })

  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: barName })).toBeVisible()
  const navLink = page
    .getByRole('navigation', { name: 'Admin sections' })
    .getByRole('link', { name: 'Tables', exact: true })
  await expect(navLink).toHaveAttribute('href', '/admin/tables')
  await navLink.click()

  await expect(page).toHaveURL(/\/admin\/tables$/)
  await expect(page.getByRole('heading', { name: 'Tables' })).toBeVisible()
  await expect(page).toHaveTitle('Tables — Opentap')
  await expect(
    page.getByText('No tables yet. Add your first table to generate a QR code.'),
  ).toBeVisible()
  await screenshot(page, 'admin-tables-empty.png')

  await page.getByRole('button', { name: 'Add table' }).click()
  await expect(page.getByRole('alert')).toHaveText('Table label is required.')
  await screenshot(page, 'admin-tables-validation.png')

  await page.getByLabel('Table label').fill('Patio')
  await page.getByRole('button', { name: 'Add table' }).click()
  await expect(page.getByRole('status')).toHaveText('Table added.')

  const list = page.getByRole('region', { name: 'Tables list' })
  const patioRow = list.locator('.table-row').filter({ hasText: 'Table Patio' })
  await expect(patioRow).toContainText('Active')
  await expect(patioRow).toContainText('QR ready')
  await expect(page.getByRole('radio', { name: 'Table Patio' })).toBeChecked()
  const qrImage = page.getByRole('img', { name: 'QR code for table Patio' })
  await expect(qrImage).toBeVisible()
  await expect
    .poll(() =>
      qrImage.evaluate((image: HTMLImageElement) =>
        image.complete ? image.naturalWidth : 0,
      ),
    )
    .toBeGreaterThan(0)
  const oldUrl = await page.locator('.table-qr-url').innerText()
  expect(oldUrl).toMatch(/\/t\/[A-Za-z0-9_-]+$/)
  const oldToken = oldUrl.split('/t/')[1]
  await expectNoSeriousAxeViolations(page, 'admin tables created state')
  await screenshot(page, 'admin-tables-created.png')

  await page.getByRole('button', { name: 'Edit Table Patio' }).click()
  await expect(page.getByRole('heading', { name: 'Edit Table Patio' })).toBeVisible()
  await page.getByLabel('Table label').fill('Terrace')
  await page.getByRole('button', { name: 'Save changes' }).click()
  await expect(page.getByRole('status')).toHaveText('Table updated.')
  const terraceRow = list.locator('.table-row').filter({ hasText: 'Table Terrace' })
  await expect(terraceRow).toBeVisible()
  await expect(
    page.getByRole('img', { name: 'QR code for table Terrace' }),
  ).toBeVisible()
  await screenshot(page, 'admin-tables-edited.png')

  const [pngDownload] = await Promise.all([
    page.waitForEvent('download'),
    page.getByRole('link', { name: 'Download PNG QR code for table Terrace' }).click(),
  ])
  expect(pngDownload.suggestedFilename()).toBe('table-Terrace-qr.png')
  const pngPath = await pngDownload.path()
  expect(pngPath).not.toBeNull()
  expect(
    fs.readFileSync(pngPath as string).subarray(0, 8).equals(PNG_SIGNATURE),
  ).toBe(true)

  await page.getByRole('button', { name: 'Print card for table Terrace' }).click()
  expect(
    await page.evaluate(
      () => (window as Window & { __printCalls?: number }).__printCalls,
    ),
  ).toBe(1)

  await page.setViewportSize({ width: 1280, height: 900 })
  await expect(page.locator('.table-qr-card')).toBeVisible()
  const managementBox = await page.locator('.table-management').boundingBox()
  const panelBox = await page.locator('.table-qr-panel').boundingBox()
  expect(managementBox).not.toBeNull()
  expect(panelBox).not.toBeNull()
  expect(managementBox!.x + managementBox!.width).toBeLessThanOrEqual(panelBox!.x)
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBe(true)
  await screenshot(page, 'admin-tables-desktop.png')
  await page.setViewportSize({ width: 390, height: 844 })

  await expect(
    page.getByText(/Rotating this QR code replaces it everywhere.*Old printed codes stop working immediately.*Tables with active orders can't be rotated/),
  ).toBeVisible()
  page.once('dialog', async (confirmation) => {
    expect(confirmation.message()).toBe(
      "Rotate the QR code for Table Terrace? Old printed codes will stop working immediately. Tables with active orders can't be rotated.",
    )
    await confirmation.accept()
  })
  await page.getByRole('button', { name: 'Rotate QR code for table Terrace' }).click()
  await expect(page.getByRole('status')).toHaveText(
    'QR code rotated. Old printed codes no longer work.',
  )
  await expect.poll(async () => page.locator('.table-qr-url').innerText()).not.toBe(oldUrl)
  const newUrl = await page.locator('.table-qr-url').innerText()
  const newToken = newUrl.split('/t/')[1]
  expect(newToken).not.toBe(oldToken)
  expect((await context.request.get(`/api/bars/_tables/${oldToken}`)).status()).toBe(404)
  expect((await context.request.get(`/api/bars/_tables/${newToken}`)).status()).toBe(200)
  await screenshot(page, 'admin-tables-rotated.png')

  page.once('dialog', async (confirmation) => {
    expect(confirmation.message()).toBe(
      "Deactivate Table Terrace? Its QR code will stop working. Tables with active orders can't be deactivated.",
    )
    await confirmation.accept()
  })
  await page.getByRole('button', { name: 'Deactivate Table Terrace' }).click()
  await expect(page.getByRole('status')).toHaveText('Table deactivated.')
  await expect(terraceRow).toContainText('Inactive')
  await expect(terraceRow).toContainText('QR disabled')
  await expect(
    page.getByText('Table Terrace is inactive — reactivate it to generate a QR code.'),
  ).toBeVisible()
  await expect(page.getByRole('img', { name: 'QR code for table Terrace' })).toHaveCount(0)
  expect((await context.request.get(`/api/bars/_tables/${newToken}`)).status()).toBe(410)
  await expectNoSeriousAxeViolations(page, 'admin tables deactivated state')
  await screenshot(page, 'admin-tables-deactivated.png')

  await page.getByRole('button', { name: 'Reactivate Table Terrace' }).click()
  await expect(page.getByRole('status')).toHaveText('Table reactivated.')
  await expect(terraceRow).toContainText('Active')
  await expect(
    page.getByRole('img', { name: 'QR code for table Terrace' }),
  ).toBeVisible()
  await screenshot(page, 'admin-tables-reactivated.png')

  await expect(page.locator('.admin-table-qr > .notice')).toBeVisible()
  await page.emulateMedia({ media: 'print' })
  await expect(page.locator('.table-qr-card')).toBeVisible()
  await expect(page.locator('.table-management')).toBeHidden()
  await expect(page.locator('.table-qr-controls')).toBeHidden()
  await expect(page.locator('.admin-table-qr > .notice')).toBeHidden()
  await screenshot(page, 'admin-tables-print.png')
  await page.emulateMedia({ media: 'screen' })

  await page.getByLabel('Starting number').fill('7')
  await page.getByLabel('Number of tables').fill('3')
  await page.getByRole('button', { name: 'Create tables' }).click()
  await expect(page.getByRole('status')).toHaveText('Created 3 tables.')
  await expect(page.getByRole('radio', { name: 'Table 7' })).toBeVisible()
  await expect(page.getByRole('radio', { name: 'Table 8' })).toBeVisible()
  await expect(page.getByRole('radio', { name: 'Table 9' })).toBeVisible()

  await page.getByRole('button', { name: 'Print all QR cards' }).click()
  const printAllSheet = page.getByRole('region', {
    name: 'Print all table QR cards',
  })
  await expect(printAllSheet).toBeVisible()
  const printCards = printAllSheet.locator('.print-all-card')
  await expect(printCards).toHaveCount(4)
  for (const tableLabel of ['Terrace', '7', '8', '9']) {
    const card = printCards.filter({ hasText: `Table ${tableLabel}` })
    await expect(card).toBeVisible()
    await expect(card.locator('.table-qr-url')).toContainText(/\/t\/[A-Za-z0-9_-]+$/)
  }
  await expect
    .poll(() =>
      page.evaluate(
        () => (window as Window & { __printCalls?: number }).__printCalls,
      ),
    )
    .toBe(2)
  expect(
    await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth),
  ).toBe(true)
  await expectNoSeriousAxeViolations(page, 'admin tables bulk print-all state')
  await screenshot(page, 'admin-tables-print-all.png')

  await page.emulateMedia({ media: 'print' })
  await expect(printAllSheet).toBeVisible()
  await expect(printCards).toHaveCount(4)
  await expect(printCards.first()).toBeVisible()
  await expect(page.locator('.table-management')).toBeHidden()
  await expect(page.locator('.table-qr-panel')).toBeHidden()
  await page.emulateMedia({ media: 'screen' })
})
