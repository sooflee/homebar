import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('guest cart dialog traps focus, closes on Escape, and restores focus', async ({
  page,
}) => {
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()

  await page.getByRole('button', { name: 'Add Negroni' }).click()
  const cartTrigger = page.getByRole('button', { name: 'Cart (1)' })
  await cartTrigger.click()

  const dialog = page.getByRole('dialog', { name: 'Your cart' })
  await expect(dialog).toBeVisible()
  const close = dialog.getByRole('button', { name: 'Close' })
  const placeOrder = dialog.getByRole('button', { name: 'Place order' })
  await expect(close).toBeFocused()

  const focusableCount = await dialog
    .locator(
      'a[href], button:not([disabled]), input:not([disabled]), select, textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
    )
    .count()
  for (let index = 0; index < focusableCount + 2; index += 1) {
    await page.keyboard.press('Tab')
    const insideDialog = await page.evaluate(
      () => document.activeElement?.closest('[role="dialog"]') !== null,
    )
    expect(insideDialog).toBe(true)
  }

  await placeOrder.focus()
  await page.keyboard.press('Tab')
  await expect(close).toBeFocused()

  await close.focus()
  await page.keyboard.press('Shift+Tab')
  await expect(placeOrder).toBeFocused()

  await close.focus()
  await screenshot(page, 'dialog-a11y-cart.png')

  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(cartTrigger).toBeFocused()
})

test('feedback dialog traps focus, closes on Escape, and restores focus', async ({
  page,
}) => {
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()

  const trigger = page.getByRole('button', { name: 'Send feedback' })
  await trigger.focus()
  await page.keyboard.press('Enter')

  const dialog = page.getByRole('dialog', { name: 'Send feedback' })
  await expect(dialog).toBeVisible()
  const close = dialog.getByRole('button', { name: 'Close' })
  await expect(close).toBeFocused()

  await dialog.getByLabel('Message').fill('Love the new menu')

  for (let index = 0; index < 5; index += 1) {
    await page.keyboard.press('Tab')
    const insideDialog = await page.evaluate(
      () => document.activeElement?.closest('[role="dialog"]') !== null,
    )
    expect(insideDialog).toBe(true)
  }

  const send = dialog.getByRole('button', { name: 'Send' })
  await expect(send).toBeEnabled()
  await send.focus()
  await page.keyboard.press('Tab')
  await expect(close).toBeFocused()

  await close.focus()
  await page.keyboard.press('Shift+Tab')
  await expect(send).toBeFocused()

  await screenshot(page, 'dialog-a11y-feedback.png')

  await page.keyboard.press('Escape')
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(trigger).toBeFocused()
})

test('feedback dialog opened by pointer restores focus to Send feedback on close', async ({
  page,
}) => {
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()

  const trigger = page.getByRole('button', { name: 'Send feedback' })
  await trigger.click()

  const dialog = page.getByRole('dialog', { name: 'Send feedback' })
  await expect(dialog).toBeVisible()
  const close = dialog.getByRole('button', { name: 'Close' })
  await expect(close).toBeFocused()

  await screenshot(page, 'dialog-a11y-feedback-pointer.png')

  await close.click()
  await expect(page.getByRole('dialog')).toHaveCount(0)
  await expect(trigger).toBeFocused()
})
