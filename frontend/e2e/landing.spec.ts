import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('landing page shows Opentap and reaches the API', async ({ page }) => {
  const healthResponse = page.waitForResponse('**/api/health')
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Opentap' })).toBeVisible()
  await expect(page.getByLabel('Restaurant link or slug')).toBeVisible()
  await expect(page.getByLabel('Restaurant link or slug')).toHaveAttribute(
    'placeholder',
    'demo-bar or /b/demo-bar',
  )
  const openMenu = page.getByRole('button', { name: 'Open menu' })
  await expect(openMenu).toBeVisible()
  await expect(openMenu).toBeDisabled()
  await page.getByLabel('Restaurant link or slug').fill('   ')
  await expect(openMenu).toBeDisabled()
  await page.getByLabel('Restaurant link or slug').fill('')
  await healthResponse
  await expect(page.getByText(/Checking API|API and database are reachable/)).toHaveCount(0)
  await screenshot(page, 'landing.png')
})

test('landing page shows a plain-language message when the restaurant service is unreachable', async ({
  page,
}) => {
  await page.route('**/api/health', (route) => route.abort())
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Opentap' })).toBeVisible()
  await expect(page.getByRole('status')).toHaveText(
    "We can't reach the restaurant service right now. Try again in a moment.",
  )
  await expect(page.getByLabel('Restaurant link or slug')).toBeVisible()
  await screenshot(page, 'landing-service-error.png')
})

test('landing page opens the demo bar menu from a typed bar code', async ({ page }) => {
  await page.goto('/')
  await page.getByLabel('Restaurant link or slug').fill(' /b/demo-bar ')
  await page.getByRole('button', { name: 'Open menu' }).click()
  await expect(page).toHaveURL(/\/b\/demo-bar$/)
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await screenshot(page, 'landing-guest-navigated.png')
})

test('landing page opens the demo bar menu from a pasted guest link', async ({ page }) => {
  await page.goto('/')
  await page.getByLabel('Restaurant link or slug').fill('http://127.0.0.1:4173/b/demo-bar')
  await page.getByRole('button', { name: 'Open menu' }).click()
  await expect(page).toHaveURL(/\/b\/demo-bar$/)
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await screenshot(page, 'landing-guest-pasted-link.png')
})
