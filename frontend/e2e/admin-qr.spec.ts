import { expect, test, type Page } from '@playwright/test'

import { screenshot } from './helpers'

async function signInAsDemoAdmin(page: Page) {
  await page.goto('/admin')
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()
  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByLabel('Password').fill('demo-password')
  await page.getByRole('button', { name: 'Log in' }).click()
  await expect(page).toHaveURL(/\/admin$/)
  await expect(page.getByRole('heading', { name: 'Guest menu link' })).toBeVisible()
}

test('admin signs in and sees guest link, copy button, and QR code', async ({
  context,
  page,
}) => {
  await context.grantPermissions(['clipboard-read', 'clipboard-write'])

  await page.goto('/admin')
  await expect(page).toHaveURL(/\/login$/)
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()
  await expect(page.getByLabel('Email')).toBeVisible()
  await expect(page.getByLabel('Password')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Log in' })).toBeVisible()
  await screenshot(page, 'admin-sign-in.png')

  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByLabel('Password').fill('demo-password')
  await page.getByRole('button', { name: 'Log in' }).click()

  await expect(page).toHaveURL(/\/admin$/)
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Guest menu link' })).toBeVisible()

  const guestUrl = `${new URL(page.url()).origin}/b/demo-bar`
  const link = page.getByRole('link', { name: guestUrl })
  await expect(link).toBeVisible()
  await expect(link).toHaveAttribute('href', guestUrl)

  const qr = page.getByRole('img', { name: `QR code for ${guestUrl}` })
  await expect(qr).toBeVisible()
  await expect(qr.locator('svg')).toBeVisible()
  await expect(qr.locator('svg path').first()).toBeVisible()

  const fitsViewport = await page.evaluate(
    () => document.documentElement.scrollWidth <= window.innerWidth,
  )
  expect(fitsViewport).toBe(true)
  await screenshot(page, 'admin-qr-dashboard.png')

  await page.getByRole('button', { name: 'Copy link' }).click()
  await expect(page.getByRole('button', { name: 'Copied' })).toBeVisible()
  const clipboardText = await page.evaluate(() => navigator.clipboard.readText())
  expect(clipboardText).toBe(guestUrl)
  await screenshot(page, 'admin-qr-copied.png')
})

test('copy link reports Copy failed when the clipboard rejects', async ({ page }) => {
  const pageErrors: string[] = []
  page.on('pageerror', (error) => pageErrors.push(error.message))
  await page.addInitScript(() => {
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText: () => Promise.reject(new Error('clipboard blocked')) },
    })
  })

  await signInAsDemoAdmin(page)
  await page.getByRole('button', { name: 'Copy link' }).click()
  await expect(page.getByRole('button', { name: 'Copy failed' })).toBeVisible()
  expect(pageErrors).toEqual([])
  await screenshot(page, 'admin-qr-copy-failed.png')
})

test('admin sign-in rejects a wrong password', async ({ page }) => {
  await page.goto('/admin')
  await expect(page).toHaveURL(/\/login$/)

  await page.getByLabel('Email').fill('demo@example.com')
  await page.getByLabel('Password').fill('wrong-password')
  await page.getByRole('button', { name: 'Log in' }).click()

  await expect(page.getByRole('alert')).toHaveText('Invalid email or password')
  await expect(page.getByRole('heading', { name: 'Guest menu link' })).toHaveCount(0)
  await screenshot(page, 'admin-sign-in-error.png')
})
