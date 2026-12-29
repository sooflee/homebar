import { expect, test } from '@playwright/test'
import type { Page } from '@playwright/test'

import { axeSummary, pageDigest, personaSession } from '../personas/helpers'
import { classifyRequest } from './readOnly'

// Read-only production persona audit. Every journey installs an /api/** route guard:
// safe reads pass through, analytics/error beacons are stubbed locally with 204, and any
// other mutation is blocked with 403 and recorded as a violation (which fails the test).
// Steps are observations for the LLM critic; strict steps (failOnError) fail on an
// assertion timeout, and guard violations always fail the test.

type AuditGuard = {
  violations: string[]
  failedResponses: string[]
}

async function installReadOnlyGuard(page: Page): Promise<AuditGuard> {
  const violations: string[] = []
  const failedResponses: string[] = []
  page.on('response', (response) => {
    if (response.status() >= 400) {
      const pathname = new URL(response.url()).pathname
      failedResponses.push(`${response.status()} ${response.request().method()} ${pathname}`)
    }
  })
  await page.route('**/api/**', async (route) => {
    const request = route.request()
    const method = request.method()
    const pathname = new URL(request.url()).pathname
    const decision = classifyRequest(method, pathname)
    if (decision === 'allow') {
      await route.continue()
      return
    }
    if (decision === 'stub') {
      await route.fulfill({ status: 204 })
      return
    }
    violations.push(`${method.toUpperCase()} ${pathname}`)
    await route.fulfill({
      status: 403,
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'read-only production audit' }),
    })
  })
  return { violations, failedResponses }
}

function failedResponseSummary(failedResponses: string[]): string {
  return failedResponses.length === 0
    ? 'failed responses: none (all responses < 400)'
    : `failed responses: ${failedResponses.join(' | ')}`
}

test('prod-guest-readonly', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 390, height: 844 })
  const guard = await installReadOnlyGuard(page)
  const s = personaSession(
    page,
    'prod-guest-readonly',
    'Read-only guest on a phone: landing, demo menu, cart dialog (never places an order), then My orders via the seeded demo guest token.',
    testInfo.project.name,
  )

  try {
    await s.step('GET / landing page and check how to enter a bar code', async () => {
      const response = await page.goto('/')
      await expect(page.getByRole('heading', { name: /Homebar|Opentap/ })).toBeVisible()
      await expect(page.getByLabel(/^(Bar|Restaurant) link or slug$/)).toBeVisible()
      await s.shot('landing')
      return `status=${response?.status() ?? 'none'} ${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
    })

    await s.step('enter demo-bar and open the guest menu', async () => {
      await page.getByLabel(/^(Bar|Restaurant) link or slug$/).fill('demo-bar')
      await page.getByRole('button', { name: 'Open menu' }).click()
      await page.waitForSelector('.menu')
      await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
      await s.shot('guest-menu')
      return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
    })

    await s.step('add a drink and open the cart dialog without placing an order', async () => {
      await page.getByRole('button', { name: 'Add Negroni' }).click()
      await page.getByRole('button', { name: 'Cart (1)' }).click()
      const dialog = page.getByRole('dialog', { name: 'Your cart' })
      await expect(dialog).toBeVisible()
      await s.shot('guest-cart')
      return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
    })

    await s.step('GET /b/demo-bar/orders with the seeded demo guest token', async () => {
      await page.addInitScript(() => {
        localStorage.setItem('homebar_guest_token', 'demo-guest-token')
      })
      const response = await page.goto('/b/demo-bar/orders')
      await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
      await expect(page.getByText('Negroni').first()).toBeVisible()
      await page.waitForTimeout(300)
      await s.shot('my-orders')
      return `status=${response?.status() ?? 'none'} ${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
    })

    await s.step('summarize failed network responses', async () =>
      failedResponseSummary(guard.failedResponses),
    )
  } finally {
    s.save()
  }

  expect(guard.violations, 'read-only production audit attempted a mutation').toEqual([])
})

test('prod-staff-readonly', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 768, height: 1024 })
  const guard = await installReadOnlyGuard(page)
  const s = personaSession(
    page,
    'prod-staff-readonly',
    'Read-only bartender on a tablet: shift-code sign-in, view the live queue, then view the menu manager without changing statuses or menu data.',
    testInfo.project.name,
  )

  try {
    await s.step('GET /staff and sign in with the seeded demo shift code', async () => {
      const response = await page.goto('/staff')
      await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()
      await s.shot('staff-login')
      const login = `status=${response?.status() ?? 'none'} ${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
      await page.getByLabel('Shift code').fill('DEMO-2345-6789')
      await page.getByRole('button', { name: 'Start shift' }).click()
      await page.waitForURL('**/staff/queue')
      return login
    })

    await s.step(
      'GET /staff/queue and inspect the order queue without status actions',
      async () => {
        await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()
        await expect(page.getByText('Loading queue…')).toHaveCount(0)
        await expect(page.getByRole('link', { name: 'Menu' })).toBeVisible()
        await expect(page.getByRole('button', { name: 'New walk-up order' })).toBeVisible()
        await s.shot('staff-queue')
        return `${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
      },
      { failOnError: true },
    )

    await s.step(
      'GET /staff/menu and inspect the menu manager without submitting forms',
      async () => {
        const response = await page.goto('/staff/menu')
        await expect(page.getByRole('heading', { name: 'Menu manager' })).toBeVisible()
        await expect(page.getByRole('heading', { name: 'Categories', level: 2 })).toBeVisible()
        await expect(page.getByRole('heading', { name: 'Menu items', level: 2 })).toBeVisible()
        await expect(
          page
            .getByRole('navigation', { name: 'Staff navigation' })
            .getByRole('link', { name: 'Order queue' }),
        ).toBeVisible()
        await expect(
          page.getByRole('button', { name: /^Mark (sold out|available) / }).first(),
        ).toBeVisible()
        await expect(page.getByText('Loading menu…')).toHaveCount(0)
        await s.shot('staff-menu')
        return `status=${response?.status() ?? 'none'} ${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
      },
      { failOnError: true },
    )

    await s.step('summarize failed network responses', async () =>
      failedResponseSummary(guard.failedResponses),
    )
  } finally {
    s.save()
  }

  expect(guard.violations, 'read-only production audit attempted a mutation').toEqual([])
})

test('prod-signed-out-guards', async ({ page }, testInfo) => {
  await page.setViewportSize({ width: 1280, height: 800 })
  const guard = await installReadOnlyGuard(page)
  const s = personaSession(
    page,
    'prod-signed-out-guards',
    'A signed-out visitor opening staff/admin deep links, an unknown bar and an unknown route to check guard and recovery copy.',
    testInfo.project.name,
  )
  const routes: [string, string][] = [
    ['/staff/queue', 'staff-queue'],
    ['/staff/menu', 'staff-menu'],
    ['/admin', 'admin'],
    ['/b/does-not-exist', 'bar-not-found'],
    ['/definitely-not-a-page', 'unknown-route'],
  ]

  try {
    for (const [route, label] of routes) {
      await s.step(`visit ${route} while signed out and capture the guard state`, async () => {
        const response = await page.goto(route)
        await page.waitForTimeout(600)
        await s.shot(label)
        return `status=${response?.status() ?? 'none'} ${JSON.stringify(await pageDigest(page))} || ${await axeSummary(page)}`
      })
    }

    await s.step('summarize failed network responses', async () =>
      failedResponseSummary(guard.failedResponses),
    )
  } finally {
    s.save()
  }

  expect(guard.violations, 'read-only production audit attempted a mutation').toEqual([])
})
