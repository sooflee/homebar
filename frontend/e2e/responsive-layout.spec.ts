import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

async function loginDemoHost(page: import('@playwright/test').Page): Promise<void> {
  await page.goto('/login')
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByLabel('Password').fill('demo-password')
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/admin$/)
}

test('desktop layouts use wider or multi-column content', async ({ page }) => {
  await page.setViewportSize({ width: 1440, height: 900 })

  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  const menuWidth = await page
    .locator('.menu')
    .evaluate((el) => el.getBoundingClientRect().width)
  expect(menuWidth).toBeGreaterThan(900)
  const menuColumns = await page
    .locator('.menu-sections')
    .evaluate((el) => getComputedStyle(el).gridTemplateColumns.split(' ').length)
  expect(menuColumns).toBe(2)
  await screenshot(page, 'responsive-guest-menu-desktop.png')

  await loginDemoHost(page)
  await page.goto('/admin/orders')
  await expect(page.getByRole('heading', { name: 'Order history' })).toBeVisible()
  const ordersWidth = await page
    .locator('.admin-orders')
    .evaluate((el) => el.getBoundingClientRect().width)
  expect(ordersWidth).toBeGreaterThan(900)
  const orderColumns = await page
    .locator('.order-list')
    .evaluate((el) => getComputedStyle(el).gridTemplateColumns.split(' ').length)
  expect(orderColumns).toBe(2)
  await screenshot(page, 'responsive-admin-orders-desktop.png')

  await page.goto('/staff/menu')
  await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
  const menuManagerWidth = await page
    .locator('.menu-manager')
    .evaluate((el) => el.getBoundingClientRect().width)
  expect(menuManagerWidth).toBeGreaterThan(1000)
  const drinkColumns = await page
    .locator('.menu-list')
    .first()
    .evaluate((el) => getComputedStyle(el).gridTemplateColumns.split(' ').length)
  expect(drinkColumns).toBe(2)
  await screenshot(page, 'responsive-menu-manager-desktop.png')
})

test('mobile layouts stay single-column with no horizontal overflow', async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  const menuWidth = await page
    .locator('.menu')
    .evaluate((el) => el.getBoundingClientRect().width)
  expect(menuWidth).toBeLessThanOrEqual(390)
  const scrollWidth = await page.evaluate(() => document.documentElement.scrollWidth)
  expect(scrollWidth).toBeLessThanOrEqual(390)
  await screenshot(page, 'responsive-guest-menu-mobile.png')
})
