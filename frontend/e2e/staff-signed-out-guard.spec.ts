import AxeBuilder from '@axe-core/playwright'
import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('signed-out visitors get the same sign-in guard on queue and menu pages', async ({
  page,
}) => {
  const routes = [
    { path: '/staff/queue', shot: 'staff-signed-out-guard-queue.png' },
    { path: '/staff/menu', shot: 'staff-signed-out-guard-menu.png' },
  ]

  for (const { path, shot } of routes) {
    await page.goto(path)
    await expect(
      page.getByRole('heading', { level: 1, name: 'Staff sign in required' }),
    ).toBeVisible()
    await expect(page).toHaveTitle('Staff sign in required — Opentap')
    await expect(page.getByRole('heading', { name: 'Menu manager' })).toHaveCount(0)
    await expect(page.getByRole('alert')).toHaveText('Sign in as staff or admin to continue.')

    const staffLink = page.getByRole('link', { name: 'Staff sign in' })
    const hostLink = page.getByRole('link', { name: 'Host log in' })
    await expect(staffLink).toBeVisible()
    await expect(staffLink).toHaveAttribute('href', '/staff')
    await expect(hostLink).toBeVisible()
    await expect(hostLink).toHaveAttribute('href', '/login')
    for (const link of [staffLink, hostLink]) {
      const box = await link.boundingBox()
      expect(box?.height ?? 0).toBeGreaterThanOrEqual(44)
    }

    const results = await new AxeBuilder({ page }).analyze()
    const headingViolations = results.violations.filter(
      (violation) => violation.id === 'page-has-heading-one',
    )
    expect(headingViolations).toEqual([])
    await screenshot(page, shot)
  }

  await page.goto('/staff/queue')
  await page.getByRole('link', { name: 'Host log in' }).click()
  await page.waitForURL('**/login')
  await expect(page.getByRole('heading', { name: 'Log in' })).toBeVisible()
  await screenshot(page, 'staff-signed-out-guard-host-login.png')

  await page.goto('/staff/menu')
  await page.getByRole('link', { name: 'Staff sign in' }).click()
  await page.waitForURL('**/staff')
  await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()
  const staffHostLink = page.getByRole('link', { name: 'Host log in' })
  await expect(staffHostLink).toBeVisible()
  await expect(staffHostLink).toHaveAttribute('href', '/login')
})
