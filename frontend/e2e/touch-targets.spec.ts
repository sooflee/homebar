import { expect, test, type Locator, type Page } from '@playwright/test'

import { screenshot } from './helpers'

const DEMO_TOKEN_SCRIPT = () => {
  localStorage.setItem('homebar_guest_token', 'demo-guest-token')
}

async function expectMinTarget(page: Page, locator: Locator): Promise<void> {
  const count = await locator.count()
  expect(count, 'expected at least one target to measure').toBeGreaterThan(0)
  const viewport = page.viewportSize()
  for (let index = 0; index < count; index += 1) {
    const target = locator.nth(index)
    await expect(target).toBeVisible()
    const box = await target.boundingBox()
    if (!box) {
      throw new Error(`target ${index} has no bounding box`)
    }
    const name =
      (await target.getAttribute('aria-label')) ?? (await target.textContent()) ?? ''
    const label = name.trim() || `target ${index}`
    expect(
      box.width,
      `"${label}" width ${box.width}px is below 44px at viewport ${JSON.stringify(viewport)}`,
    ).toBeGreaterThanOrEqual(44)
    expect(
      box.height,
      `"${label}" height ${box.height}px is below 44px at viewport ${JSON.stringify(viewport)}`,
    ).toBeGreaterThanOrEqual(44)
  }
}

test('guest menu Add pills and header links are at least 44x44', async ({ page }) => {
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()

  await expectMinTarget(page, page.getByRole('button', { name: /^Add / }))
  await expectMinTarget(page, page.getByRole('link', { name: 'My orders' }))
  await expectMinTarget(page, page.getByRole('button', { name: 'Send feedback' }))
  await screenshot(page, 'touch-targets-guest-menu.png')
})

test('guest cart Close and quantity steppers are at least 44x44 without overflow', async ({
  page,
}) => {
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await page.getByRole('button', { name: 'Add Margarita' }).click()
  await page.getByRole('button', { name: 'Add Sparkling Water' }).click()
  await page.getByRole('button', { name: 'Cart (3)' }).click()

  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()
  await expectMinTarget(page, dialog.getByRole('button', { name: 'Close' }))
  const steppers = dialog.getByRole('button', { name: /^(Decrease|Increase) / })
  await expect(steppers).toHaveCount(6)
  for (const drink of ['Negroni', 'Margarita', 'Sparkling Water']) {
    await expectMinTarget(page, dialog.getByRole('button', { name: `Decrease ${drink}` }))
    await expectMinTarget(page, dialog.getByRole('button', { name: `Increase ${drink}` }))
  }

  const dialogSize = await dialog.evaluate((element) => ({
    scrollWidth: element.scrollWidth,
    clientWidth: element.clientWidth,
  }))
  expect(dialogSize.scrollWidth).toBeLessThanOrEqual(dialogSize.clientWidth)
  const pageScrollWidth = await page.evaluate(() => document.documentElement.scrollWidth)
  expect(pageScrollWidth).toBeLessThanOrEqual(390)
  await screenshot(page, 'touch-targets-guest-cart.png')
})

test('guest feedback dialog controls are at least 44x44', async ({ page }) => {
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await page.getByRole('button', { name: 'Send feedback' }).click()

  const dialog = page.getByRole('dialog', { name: 'Send feedback' })
  await expect(dialog).toBeVisible()
  await expectMinTarget(page, dialog.getByRole('button', { name: 'Close' }))
  await expectMinTarget(page, dialog.getByRole('button', { name: 'Send', exact: true }))
  await screenshot(page, 'touch-targets-feedback-dialog.png')
})

test('my orders links and Order again are at least 44x44', async ({ page }) => {
  await page.addInitScript(DEMO_TOKEN_SCRIPT)
  await page.goto('/b/demo-bar/orders')
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  await expect(page.locator('.order-card').first()).toBeVisible()

  await expectMinTarget(page, page.getByRole('link', { name: 'Back to menu' }))
  await expectMinTarget(page, page.getByRole('button', { name: 'Send feedback' }))
  const orderAgain = page.getByRole('link', { name: /^Order again: / })
  await expect(orderAgain).toHaveCount(3)
  await expectMinTarget(page, orderAgain)
  await screenshot(page, 'touch-targets-my-orders.png')
})


test('admin navigation links and menu-manager availability toggle have 44px targets', async ({
  page,
}) => {
  await page.goto('/login')
  await expectMinTarget(page, page.getByRole('link', { name: 'Sign up' }))

  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByLabel('Password').fill('demo-password')
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/admin$/)
  await expect(page.getByRole('link', { name: 'View guest menu' })).toBeVisible()
  await expectMinTarget(page, page.getByRole('link', { name: 'View guest menu' }))
  await expectMinTarget(page, page.locator('.admin-guest-url a'))

  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  await expect(page.getByRole('checkbox', { name: 'Available' })).toBeChecked()
  const availableRow = page.locator('label.field-checkbox')
  await expectMinTarget(page, availableRow)
  await screenshot(page, 'touch-targets-menu-manager-available.png')
})

test('guest cart Place order stays visible on a 320x568 phone', async ({ page }) => {
  await page.setViewportSize({ width: 320, height: 568 })
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await page.getByRole('button', { name: 'Add Negroni' }).click()
  await page.getByRole('button', { name: 'Add Margarita' }).click()
  await page.getByRole('button', { name: 'Cart (2)' }).click()

  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()
  const placeOrder = dialog.getByRole('button', { name: 'Place order' })
  await expect(placeOrder).toBeVisible()
  const box = await placeOrder.boundingBox()
  expect(box).not.toBeNull()
  expect(box?.y ?? 0).toBeGreaterThanOrEqual(0)
  expect((box?.y ?? 0) + (box?.height ?? 0)).toBeLessThanOrEqual(568)
  const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth)
  expect(scrollWidth).toBeLessThanOrEqual(320)
  await screenshot(page, 'touch-targets-guest-cart-320.png')
})
