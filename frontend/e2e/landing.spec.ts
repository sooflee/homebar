import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('landing page shows Homebar and reaches the API', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Homebar' })).toBeVisible()
  await expect(page.getByLabel('Bar code')).toBeVisible()
  const openMenu = page.getByRole('button', { name: 'Open menu' })
  await expect(openMenu).toBeVisible()
  await expect(openMenu).toBeDisabled()
  await page.getByLabel('Bar code').fill('   ')
  await expect(openMenu).toBeDisabled()
  await page.getByLabel('Bar code').fill('')
  await expect(page.getByText('API and database are reachable.')).toBeVisible()
  await screenshot(page, 'landing.png')
})

test('landing page opens the demo bar menu from a typed bar code', async ({ page }) => {
  await page.goto('/')
  await page.getByLabel('Bar code').fill(' /b/demo-bar ')
  await page.getByRole('button', { name: 'Open menu' }).click()
  await expect(page).toHaveURL(/\/b\/demo-bar$/)
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await screenshot(page, 'landing-guest-navigated.png')
})
