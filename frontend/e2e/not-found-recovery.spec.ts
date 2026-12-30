import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('restaurant not found retries inline to the demo bar menu', async ({ page }) => {
  await page.goto('/b/does-not-exist')

  await expect(page.getByRole('heading', { name: 'Restaurant not found' })).toBeVisible()
  await expect(page.locator('main p')).toHaveText(
    "We couldn't find a restaurant at this link. Check the link for typos, or use Back to Opentap.",
  )
  const input = page.getByLabel('Restaurant link or slug')
  await expect(input).toHaveValue('/b/does-not-exist')
  const openMenu = page.getByRole('button', { name: 'Open menu' })
  await expect(openMenu).toBeEnabled()
  await screenshot(page, 'not-found-restaurant.png')

  await input.fill('demo-bar')
  await openMenu.click()
  await expect(page).toHaveURL(/\/b\/demo-bar$/)
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await screenshot(page, 'not-found-restaurant-recovered.png')
})

test('orders not found retries inline to the demo bar menu', async ({ page }) => {
  await page.goto('/b/does-not-exist/orders')

  await expect(page.getByRole('heading', { name: 'Restaurant not found' })).toBeVisible()
  const input = page.getByLabel('Restaurant link or slug')
  await expect(input).toHaveValue('/b/does-not-exist')
  await expect(page.getByRole('button', { name: 'Open menu' })).toBeEnabled()
  await screenshot(page, 'not-found-orders-retry.png')

  await input.fill('demo-bar')
  await page.getByRole('button', { name: 'Open menu' }).click()
  await expect(page).toHaveURL(/\/b\/demo-bar$/)
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
})

test('unknown route offers recovery links to menu, host login, and staff entry', async ({
  page,
}) => {
  await page.goto('/tables')

  await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible()
  const menu = page.getByRole('link', { name: 'Open a menu' })
  const login = page.getByRole('link', { name: 'Host log in' })
  const staff = page.getByRole('link', { name: 'Staff entry' })
  await expect(menu).toHaveAttribute('href', '/')
  await expect(login).toHaveAttribute('href', '/login')
  await expect(staff).toHaveAttribute('href', '/staff')
  await screenshot(page, 'not-found-page.png')

  await staff.click()
  await expect(page).toHaveURL(/\/staff$/)
  await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()
  await screenshot(page, 'not-found-page-staff.png')
})
