import { expect, test, type Page } from '@playwright/test'

import { screenshot } from './helpers'

const VIEWPORTS = [
  { width: 1024, height: 768 },
  { width: 1440, height: 900 },
]

const DEMO_TOKEN_SCRIPT = () => {
  localStorage.setItem('homebar_guest_token', 'demo-guest-token')
}

async function assertNoHorizontalOverflow(page: Page): Promise<void> {
  const fits = await page.evaluate(
    () => document.documentElement.scrollWidth <= window.innerWidth,
  )
  expect(fits, 'page has horizontal overflow').toBe(true)
}

async function assertWideMain(
  page: Page,
  selector: string,
  viewportWidth: number,
): Promise<void> {
  const locator = page.locator(selector)
  await expect(locator).toBeVisible()
  const box = await locator.boundingBox()
  expect(box, `${selector} has no bounding box`).not.toBeNull()
  expect(
    box!.width,
    `${selector} width ${box!.width}px is below 75% of ${viewportWidth}px`,
  ).toBeGreaterThanOrEqual(viewportWidth * 0.75)
  await assertNoHorizontalOverflow(page)
}

async function assertSideBySide(
  page: Page,
  selectorA: string,
  selectorB: string,
  indexA = 0,
  indexB = 0,
): Promise<void> {
  const first = page.locator(selectorA).nth(indexA)
  const second = page.locator(selectorB).nth(indexB)
  await expect(first).toBeVisible()
  await expect(second).toBeVisible()
  const boxA = await first.boundingBox()
  const boxB = await second.boundingBox()
  expect(boxA, `${selectorA}[${indexA}] has no bounding box`).not.toBeNull()
  expect(boxB, `${selectorB}[${indexB}] has no bounding box`).not.toBeNull()
  const rightA = boxA!.x + boxA!.width
  expect(
    rightA,
    `${selectorA}[${indexA}] right edge ${rightA} should be left of ${selectorB}[${indexB}] left edge ${boxB!.x}`,
  ).toBeLessThanOrEqual(boxB!.x + 1)
}

async function assertStacked(
  page: Page,
  selector: string,
  indexA = 0,
  indexB = 1,
): Promise<void> {
  const first = page.locator(selector).nth(indexA)
  const second = page.locator(selector).nth(indexB)
  await expect(first).toBeVisible()
  await expect(second).toBeVisible()
  const boxA = await first.boundingBox()
  const boxB = await second.boundingBox()
  expect(boxA, `${selector}[${indexA}] has no bounding box`).not.toBeNull()
  expect(boxB, `${selector}[${indexB}] has no bounding box`).not.toBeNull()
  expect(
    boxB!.y,
    `${selector}[${indexB}] should start below ${selector}[${indexA}]`,
  ).toBeGreaterThanOrEqual(boxA!.y + boxA!.height)
}

async function signInStaff(page: Page): Promise<void> {
  await page.goto('/staff')
  await page.getByLabel('Shift code').fill('DEMO-2345-6789')
  await page.getByRole('button', { name: 'Start shift' }).click()
  await page.waitForURL('**/staff/queue')
}

test('guest pages use desktop width and multi-column layout at 1024 and 1440', async ({
  page,
}) => {
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  for (const viewport of VIEWPORTS) {
    await page.setViewportSize(viewport)

    await page.goto('/')
    await expect(page.getByRole('heading', { name: 'Opentap' })).toBeVisible()
    await assertWideMain(page, '.landing', viewport.width)
    await screenshot(page, `desktop-landing-${viewport.width}.png`)

    await page.goto('/b/demo-bar')
    await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
    await assertWideMain(page, '.menu', viewport.width)
    await assertSideBySide(page, '.menu-section', '.menu-section', 0, 1)
    await screenshot(page, `desktop-guest-menu-${viewport.width}.png`)

    await page.goto('/b/demo-bar/orders')
    await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
    await expect(page.locator('.order-card').first()).toBeVisible()
    await assertWideMain(page, '.orders-page', viewport.width)
    await assertSideBySide(page, '.order-card', '.order-card', 0, 1)
    await screenshot(page, `desktop-guest-orders-${viewport.width}.png`)
  }
})

test('staff queue and menu manager use desktop layout at 1024 and 1440', async ({
  page,
}) => {
  await signInStaff(page)
  await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible()

  for (const viewport of VIEWPORTS) {
    await page.setViewportSize(viewport)

    await page.goto('/staff/queue')
    await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
    await expect(page.getByRole('button', { name: 'Sign out' })).toBeVisible()
    await assertWideMain(page, '.staff-queue', viewport.width)
    await screenshot(page, `desktop-staff-queue-${viewport.width}.png`)

    await page.goto('/staff/menu')
    await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
    await expect(page.locator('.menu-section-categories')).toBeVisible()
    await expect(page.locator('.menu-section-drinks')).toBeVisible()
    await assertWideMain(page, '.menu-manager', viewport.width)
    await assertSideBySide(page, '.menu-section-categories', '.menu-section-drinks')
    if (viewport.width === 1440) {
      const scrollHeight = await page.evaluate(
        () => document.documentElement.scrollHeight,
      )
      expect(
        scrollHeight,
        'menu manager should be shorter than 1900px at 1440x900',
      ).toBeLessThan(1900)
    }
    await screenshot(page, `desktop-menu-manager-${viewport.width}.png`)
  }
})

test('admin screens use desktop layout at 1024 and 1440', async ({ page }) => {
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByLabel('Password').fill('demo-password')
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/admin$/)
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()

  await page.route('**/api/admin/tables**', async (route) => {
    const request = route.request()
    const url = new URL(request.url())
    if (url.pathname === '/api/admin/tables' && request.method() === 'GET') {
      return route.fulfill({
        status: 200,
        contentType: 'application/json',
        body: JSON.stringify({
          tables: [
            {
              id: 'tbl-desktop',
              label: 'Table 1',
              number: '1',
              qr_token: 'token-desktop',
              is_active: true,
              created_at: '2026-12-21T12:00:00Z',
              updated_at: '2026-12-21T12:00:00Z',
            },
          ],
        }),
      })
    }
    return route.fulfill({ status: 404, body: 'Not found' })
  })

  for (const viewport of VIEWPORTS) {
    await page.setViewportSize(viewport)

    await page.goto('/admin')
    await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
    await expect(page.locator('.admin-guest-share')).toBeVisible()
    await assertWideMain(page, '.admin-dashboard', viewport.width)
    await assertSideBySide(page, '.admin-sections', '.admin-guest-share')
    const sectionsBox = await page.locator('.admin-sections').boundingBox()
    const logoutBox = await page.locator('.admin-logout').boundingBox()
    expect(sectionsBox, '.admin-sections has no bounding box').not.toBeNull()
    expect(logoutBox, '.admin-logout has no bounding box').not.toBeNull()
    expect(
      logoutBox!.width,
      'logout button should size to its content, not stretch across the column',
    ).toBeLessThan(sectionsBox!.width / 2)
    expect(
      logoutBox!.y - (sectionsBox!.y + sectionsBox!.height),
      'admin dashboard grid rows should not stretch vertically',
    ).toBeLessThanOrEqual(60)
    await screenshot(page, `desktop-admin-dashboard-${viewport.width}.png`)

    await page.goto('/admin/settings')
    await expect(page.getByRole('heading', { name: 'Bar settings' })).toBeVisible()
    await expect(page.locator('.settings-form')).toBeVisible()
    await expect(page.locator('.guest-link')).toBeVisible()
    await assertWideMain(page, '.admin-settings', viewport.width)
    await assertSideBySide(page, '.settings-form', '.guest-link')
    await screenshot(page, `desktop-admin-settings-${viewport.width}.png`)

    await page.goto('/admin/shift-codes')
    await expect(page.getByRole('heading', { name: 'Shift codes' })).toBeVisible()
    await expect(page.locator('.shift-code-form')).toBeVisible()
    await expect(page.locator('.shift-code-list')).toBeVisible()
    await assertWideMain(page, '.admin-shift-codes', viewport.width)
    await assertSideBySide(page, '.shift-code-form', '.shift-code-list')
    await screenshot(page, `desktop-admin-shift-codes-${viewport.width}.png`)

    await page.goto('/admin/tables')
    await expect(page.getByRole('heading', { name: 'Tables' })).toBeVisible()
    await expect(page.locator('.table-form')).toBeVisible()
    await expect(page.locator('.table-list')).toBeVisible()
    await assertWideMain(page, '.admin-tables', viewport.width)
    await assertSideBySide(page, '.table-form', '.table-list')
    await screenshot(page, `desktop-admin-tables-${viewport.width}.png`)

    await page.goto('/admin/orders')
    await expect(page.getByRole('heading', { name: 'Order history' })).toBeVisible()
    await expect(page.locator('.order-row').first()).toBeVisible()
    await assertWideMain(page, '.admin-orders', viewport.width)
    await assertSideBySide(page, '.order-row', '.order-row', 0, 1)
    await screenshot(page, `desktop-admin-orders-${viewport.width}.png`)
  }
})

test('mobile guest menu and menu manager stay single-column at 390 and 320', async ({
  page,
}) => {
  for (const width of [390, 320]) {
    await page.setViewportSize({ width, height: 844 })
    await page.goto('/b/demo-bar')
    await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
    const display = await page
      .locator('.menu-sections')
      .evaluate((element) => getComputedStyle(element).display)
    expect(display).toBe('flex')
    await assertStacked(page, '.menu-section', 0, 1)
    await assertNoHorizontalOverflow(page)
    await screenshot(page, `mobile-guest-menu-${width}.png`)
  }

  const session = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(session.status()).toBe(200)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  await expect(page.locator('.menu-section-categories')).toBeVisible()
  await expect(page.locator('.menu-section-drinks')).toBeVisible()
  const categoriesBox = await page.locator('.menu-section-categories').boundingBox()
  const drinksBox = await page.locator('.menu-section-drinks').boundingBox()
  expect(categoriesBox).not.toBeNull()
  expect(drinksBox).not.toBeNull()
  expect(drinksBox!.y).toBeGreaterThanOrEqual(categoriesBox!.y + categoriesBox!.height)
  await assertNoHorizontalOverflow(page)
  await screenshot(page, 'mobile-menu-manager-390.png')
})
