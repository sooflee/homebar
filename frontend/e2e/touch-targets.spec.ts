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

test('guest cart controls and form fields are at least 44x44 without overflow', async ({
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

  const notes = dialog.getByLabel(/^Note for /)
  await expect(notes).toHaveCount(3)
  await expectMinTarget(page, notes)
  await expectMinTarget(page, dialog.getByLabel('Name (optional)'))
  await expectMinTarget(page, dialog.getByLabel('Order note (optional)'))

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
  await expectMinTarget(page, dialog.getByLabel('Type'))
  await expectMinTarget(page, dialog.getByLabel('Message'))

  const dialogSize = await dialog.evaluate((element) => ({
    scrollWidth: element.scrollWidth,
    clientWidth: element.clientWidth,
  }))
  expect(dialogSize.scrollWidth).toBeLessThanOrEqual(dialogSize.clientWidth)
  const pageScrollWidth = await page.evaluate(() => document.documentElement.scrollWidth)
  expect(pageScrollWidth).toBeLessThanOrEqual(390)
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
