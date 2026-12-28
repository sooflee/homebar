import { expect, test, type BrowserContext, type Page, type Route } from '@playwright/test'

import { screenshot } from './helpers'

type AdminTable = {
  id: string
  label: string
  number: string
  qr_token: string
  is_active: boolean
  created_at: string
  updated_at: string
}

const NOW = '2026-12-21T12:00:00Z'
const QR_SVG =
  '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 200 200">' +
  '<rect width="200" height="200" fill="#fff"/>' +
  '<rect x="20" y="20" width="70" height="70" fill="#000"/>' +
  '<rect x="110" y="110" width="70" height="70" fill="#000"/></svg>'

async function signInAsDemoAdmin(context: BrowserContext) {
  const response = await context.request.post('/api/auth/login', {
    data: { email: 'demo@example.com', password: 'demo-password' },
  })
  expect(response.status()).toBe(200)
}

function json(route: Route, body: unknown, status = 200) {
  return route.fulfill({
    status,
    contentType: 'application/json',
    body: JSON.stringify(body),
  })
}

/**
 * The table/QR backend APIs are delivered by #348/#349 (out of scope here), so this e2e
 * drives the admin UI against an in-memory fake of the documented admin contract:
 * GET/POST /api/admin/tables, PATCH/DELETE /api/admin/tables/{id},
 * GET /api/admin/tables/{id}/qr.svg|qr.png, POST /api/admin/tables/{id}/qr/rotate.
 */
async function mockTablesApi(page: Page, initial: AdminTable[]) {
  let tables = initial.map((item) => ({ ...item }))
  let rotations = 0
  await page.route('**/api/admin/tables**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    const method = request.method()
    const path = url.pathname

    if (path === '/api/admin/tables' && method === 'GET') {
      return json(route, { tables })
    }
    if (path === '/api/admin/tables' && method === 'POST') {
      const data = request.postDataJSON() as { label: string; number: string }
      const created: AdminTable = {
        id: `tbl-new-${tables.length + 1}`,
        label: data.label,
        number: data.number,
        qr_token: `token-new-${tables.length + 1}`,
        is_active: true,
        created_at: NOW,
        updated_at: NOW,
      }
      tables = [...tables, created]
      return json(route, { table: created }, 201)
    }

    const detail = path.match(/^\/api\/admin\/tables\/([^/]+)$/)
    if (detail && method === 'PATCH') {
      const data = request.postDataJSON() as { label: string; number: string }
      const table = tables.find((item) => item.id === detail[1])
      if (!table) return json(route, { detail: 'Table not found' }, 404)
      Object.assign(table, data, { updated_at: NOW })
      return json(route, { table })
    }
    if (detail && method === 'DELETE') {
      const table = tables.find((item) => item.id === detail[1])
      if (!table) return json(route, { detail: 'Table not found' }, 404)
      table.is_active = false
      table.updated_at = NOW
      return route.fulfill({ status: 204, body: '' })
    }

    const rotate = path.match(/^\/api\/admin\/tables\/([^/]+)\/qr\/rotate$/)
    if (rotate && method === 'POST') {
      const table = tables.find((item) => item.id === rotate[1])
      if (!table) return json(route, { detail: 'Table not found' }, 404)
      rotations += 1
      table.qr_token = `token-${rotate[1]}-rotated-${rotations}`
      table.updated_at = NOW
      return json(route, { table })
    }

    const qr = path.match(/^\/api\/admin\/tables\/([^/]+)\/(qr\.svg|qr\.png)$/)
    if (qr && method === 'GET') {
      const table = tables.find((item) => item.id === qr[1])
      if (!table || !table.is_active) {
        return route.fulfill({ status: 404, body: 'Not found' })
      }
      if (qr[2] === 'qr.svg') {
        return route.fulfill({ status: 200, contentType: 'image/svg+xml', body: QR_SVG })
      }
      return route.fulfill({
        status: 200,
        contentType: 'image/png',
        body: Buffer.from(
          'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg==',
          'base64',
        ),
      })
    }

    throw new Error(`Unhandled mocked request: ${method} ${path}`)
  })
  return tables
}

const INITIAL_TABLES: AdminTable[] = [
  {
    id: 'tbl-1',
    label: 'Table 1',
    number: '1',
    qr_token: 'token-one',
    is_active: true,
    created_at: NOW,
    updated_at: NOW,
  },
  {
    id: 'tbl-2',
    label: 'Patio 2',
    number: '2',
    qr_token: 'token-two',
    is_active: false,
    created_at: NOW,
    updated_at: NOW,
  },
]

test('admin manages tables and table QR codes from the dashboard', async ({ context, page }) => {
  await signInAsDemoAdmin(context)
  await mockTablesApi(page, INITIAL_TABLES)
  await page.addInitScript(() => {
    const tracker = window as Window & { __printCount?: number }
    tracker.__printCount = 0
    window.print = () => {
      tracker.__printCount = (tracker.__printCount ?? 0) + 1
    }
  })

  await page.goto('/admin')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  const tablesLink = page
    .getByRole('navigation', { name: 'Admin sections' })
    .getByRole('link', { name: 'Tables' })
  await expect(tablesLink).toBeVisible()
  await expect(tablesLink).toHaveAttribute('href', '/admin/tables')
  await tablesLink.click()

  await expect(page).toHaveURL(/\/admin\/tables$/)
  await expect(page.getByRole('heading', { name: 'Tables' })).toBeVisible()
  const list = page.getByRole('region', { name: 'Tables list' })
  const first = list.locator('li').filter({ hasText: 'Table 1' })
  await expect(first).toContainText('Active')
  await expect(first).toContainText('QR active')
  const inactive = list.locator('li').filter({ hasText: 'Patio 2' })
  await expect(inactive).toContainText('Inactive')
  await expect(inactive).toContainText('QR disabled')
  await expect(inactive.getByRole('button', { name: /Show QR/ })).toHaveCount(0)
  const fitsViewport = await page.evaluate(
    () => document.documentElement.scrollWidth <= window.innerWidth,
  )
  expect(fitsViewport).toBe(true)
  await screenshot(page, 'admin-tables-list.png')

  await page.getByRole('button', { name: 'Add table' }).click()
  await expect(page.getByRole('alert')).toHaveText('Table label is required.')
  await screenshot(page, 'admin-tables-validation.png')

  await page.getByLabel('Table label').fill('Bar Seat 3')
  await page.getByLabel('Table number (optional)').fill('3')
  await page.getByRole('button', { name: 'Add table' }).click()
  await expect(page.getByRole('status')).toHaveText('Table added.')
  const created = list.locator('li').filter({ hasText: 'Bar Seat 3' })
  await expect(created).toBeVisible()
  await expect(created).toContainText('/t/token-new-3')
  await screenshot(page, 'admin-tables-created.png')

  await page.getByRole('button', { name: 'Edit Table 1' }).click()
  await expect(page.getByRole('heading', { name: 'Edit Table 1' })).toBeVisible()
  await page.getByLabel('Table label').fill('Window 1')
  await page.getByRole('button', { name: 'Save changes' }).click()
  await expect(page.getByRole('status')).toHaveText('Table updated.')
  const renamed = list.locator('li').filter({ hasText: 'Window 1' })
  await expect(renamed).toBeVisible()
  await screenshot(page, 'admin-tables-edited.png')

  await page.getByRole('button', { name: 'Show QR code for Window 1' }).click()
  const dialog = page.getByRole('dialog', { name: 'QR code for Window 1' })
  await expect(dialog).toBeVisible()
  await expect(dialog.getByRole('heading', { name: 'QR code for Window 1' })).toBeVisible()
  const preview = dialog.getByRole('img', { name: 'QR code for Window 1' })
  await expect(preview).toBeVisible()
  await expect(preview.locator('img')).toHaveAttribute(
    'src',
    /\/api\/admin\/tables\/tbl-1\/qr\.svg\?v=token-one$/,
  )
  await expect(dialog.getByText('/t/token-one')).toBeVisible()
  const download = dialog.getByRole('link', { name: 'Download PNG' })
  await expect(download).toHaveAttribute('href', /\/api\/admin\/tables\/tbl-1\/qr\.png\?v=token-one$/)
  await expect(download).toHaveAttribute('download', 'window-1-qr.png')
  await expect(dialog).toContainText('Old printed codes stop working immediately')
  await dialog.getByRole('button', { name: 'Print QR' }).click()
  expect(await page.evaluate(() => (window as Window & { __printCount?: number }).__printCount)).toBe(1)
  await screenshot(page, 'admin-tables-qr-dialog.png')

  page.once('dialog', async (confirmation) => {
    expect(confirmation.message()).toBe(
      'Rotate the QR code for Window 1? Old printed codes will stop working immediately.',
    )
    await confirmation.accept()
  })
  await dialog.getByRole('button', { name: 'Rotate QR code' }).click()
  await expect(dialog.getByRole('status')).toHaveText(
    'QR code rotated. Old printed codes no longer work.',
  )
  await expect(dialog.getByText('/t/token-tbl-1-rotated-1')).toBeVisible()
  await expect(preview.locator('img')).toHaveAttribute(
    'src',
    /\/api\/admin\/tables\/tbl-1\/qr\.svg\?v=token-tbl-1-rotated-1$/,
  )
  await screenshot(page, 'admin-tables-qr-rotated.png')

  await dialog.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  page.once('dialog', async (confirmation) => {
    expect(confirmation.message()).toBe(
      'Deactivate Bar Seat 3? Its QR code will stop working.',
    )
    await confirmation.accept()
  })
  await page.getByRole('button', { name: 'Deactivate Bar Seat 3' }).click()
  await expect(page.getByRole('status')).toHaveText('Table deactivated.')
  await expect(created).toContainText('Inactive')
  await expect(created).toContainText('QR disabled')
  await expect(page.getByRole('button', { name: 'Show QR code for Bar Seat 3' })).toHaveCount(0)
  await screenshot(page, 'admin-tables-deactivated.png')
})

test('tables page shows empty and backend error states', async ({ context, page }) => {
  await signInAsDemoAdmin(context)
  let failCreate = true
  await page.route('**/api/admin/tables**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.pathname === '/api/admin/tables' && request.method() === 'GET') {
      return json(route, { tables: [] })
    }
    if (url.pathname === '/api/admin/tables' && request.method() === 'POST') {
      if (failCreate) {
        failCreate = false
        return json(route, { detail: 'A table with this label already exists' }, 409)
      }
    }
    throw new Error(`Unhandled mocked request: ${request.method()} ${url.pathname}`)
  })

  await page.goto('/admin/tables')
  await expect(page.getByText('No tables yet. Add your first table to generate a QR code.')).toBeVisible()
  await screenshot(page, 'admin-tables-empty.png')

  await page.getByLabel('Table label').fill('Table 1')
  await page.getByRole('button', { name: 'Add table' }).click()
  await expect(page.getByRole('alert')).toHaveText('A table with this label already exists')
  await screenshot(page, 'admin-tables-error.png')
})

test('table QR generation, inline rotate errors, and late rotate responses', async ({
  context,
  page,
}) => {
  await signInAsDemoAdmin(context)
  let qrToken: string | null = null
  let rotateAttempts = 0
  let markRotateStarted!: () => void
  const rotateStarted = new Promise<void>((resolve) => {
    markRotateStarted = resolve
  })
  let releaseRotate!: () => void
  const rotateGate = new Promise<void>((resolve) => {
    releaseRotate = resolve
  })
  await page.route('**/api/admin/tables**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.pathname === '/api/admin/tables' && request.method() === 'GET') {
      return json(route, { tables: [{ ...INITIAL_TABLES[0], qr_token: qrToken }] })
    }
    if (
      url.pathname === '/api/admin/tables/tbl-1/qr/rotate' &&
      request.method() === 'POST'
    ) {
      rotateAttempts += 1
      if (rotateAttempts === 1) {
        qrToken = 'token-generated'
        return json(route, { table: { ...INITIAL_TABLES[0], qr_token: qrToken } })
      }
      if (rotateAttempts === 2) {
        return json(route, { detail: 'QR rotation unavailable' }, 500)
      }
      markRotateStarted()
      await rotateGate
      qrToken = 'token-late'
      return json(route, { table: { ...INITIAL_TABLES[0], qr_token: qrToken } })
    }
    if (url.pathname === '/api/admin/tables/tbl-1/qr.svg' && request.method() === 'GET') {
      return route.fulfill({ status: 200, contentType: 'image/svg+xml', body: QR_SVG })
    }
    throw new Error(`Unhandled mocked request: ${request.method()} ${url.pathname}`)
  })
  page.on('dialog', (confirmation) => void confirmation.accept())

  await page.goto('/admin/tables')
  await expect(page.getByRole('heading', { name: 'Tables' })).toBeVisible()
  await expect(page.getByText('QR not generated')).toBeVisible()
  await expect(page.getByText('No QR code yet.')).toBeVisible()

  await page.getByRole('button', { name: 'Generate QR code for Table 1' }).click()
  await expect(page.getByRole('status')).toHaveText('QR code generated.')
  const row = page.getByRole('region', { name: 'Tables list' }).locator('li').first()
  await expect(row).toContainText('QR active')
  await expect(row).toContainText('/t/token-generated')

  await page.getByRole('button', { name: 'Show QR code for Table 1' }).click()
  const dialog = page.getByRole('dialog', { name: 'QR code for Table 1' })
  await dialog.getByRole('button', { name: 'Rotate QR code' }).click()
  await expect(dialog.getByRole('alert')).toHaveText('QR rotation unavailable')
  await screenshot(page, 'admin-tables-qr-error.png')

  await dialog.getByRole('button', { name: 'Rotate QR code' }).click()
  await rotateStarted
  await dialog.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  releaseRotate()
  await expect(row).toContainText('/t/token-late')
  await expect(page.getByRole('dialog')).toHaveCount(0)
})

test('tables page uses a two-column desktop layout', async ({ context, page }) => {
  await signInAsDemoAdmin(context)
  await mockTablesApi(page, INITIAL_TABLES)
  await page.setViewportSize({ width: 1280, height: 900 })
  await page.goto('/admin/tables')
  await expect(page.getByRole('heading', { name: 'Tables' })).toBeVisible()
  const formBox = await page.locator('.table-form').boundingBox()
  const listBox = await page.locator('.table-list').boundingBox()
  expect(formBox).not.toBeNull()
  expect(listBox).not.toBeNull()
  expect(formBox!.x + formBox!.width).toBeLessThanOrEqual(listBox!.x)
  await screenshot(page, 'admin-tables-desktop.png')
})
