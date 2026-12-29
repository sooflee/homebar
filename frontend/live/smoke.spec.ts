import { screenshot } from '../e2e/helpers'
import { expect, test } from './fixtures'

// Read-only production smoke: hits the live Pages origin (SPA + Pages Functions /api proxy
// -> Cloudflare Worker -> D1). Never creates orders or mutates data. The shared fixture in
// ./fixtures installs a read-only /api/** guard on every page test (safe reads pass through,
// funnel/error beacons are stubbed with 204, other mutations are blocked and fail the test).

test('API health + database are reachable through the Pages proxy', async ({ request }) => {
  const response = await request.get('/api/health')
  expect(response.status()).toBe(200)
  const body = (await response.json()) as {
    status: string
    database: boolean
    release?: string
  }
  expect(body.status).toBe('ok')
  expect(body.database).toBe(true)
  expect(typeof body.release).toBe('string')
  expect((body.release ?? '').length).toBeGreaterThan(0)
})

test('deployed release matches the last approved deploy', async ({ request }) => {
  const expected = process.env.EXPECTED_RELEASE?.trim()
  test.skip(!expected, 'EXPECTED_RELEASE not set (set it to the main short SHA)')
  const healthResponse = await request.get('/api/health')
  expect(healthResponse.status()).toBe(200)
  const health = (await healthResponse.json()) as { release?: string }
  expect(health.release, 'Worker/API release differs from last approved deploy').toBe(expected)
  const htmlResponse = await request.get('/')
  expect(htmlResponse.status()).toBe(200)
  const html = await htmlResponse.text()
  const match = /<meta name="homebar-release" content="([^"]+)"/.exec(html)
  expect(match?.[1], 'Pages SPA build release meta is missing or differs from last approved deploy').toBe(
    expected,
  )
})

test('landing page renders and reaches the API', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: /Homebar|Opentap/ })).toBeVisible()
  await expect(page.getByText(/Checking API|API and database are reachable/)).toHaveCount(0)
  await expect(page.getByLabel(/^(Bar|Restaurant) link or slug$/)).toBeVisible()
  await screenshot(page, 'live-landing.png')
})

test('seeded demo bar menu loads from production D1', async ({ page }) => {
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Classics' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Beer & Wine' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Add Negroni' })).toBeVisible()
  await expect(page.getByText('Sold out')).toBeVisible()
  await expect(page.getByText('Free', { exact: true })).toBeVisible()
  await screenshot(page, 'live-guest-menu.png')
})

test('unknown bar slug shows the not-found state, not a crash', async ({ page }) => {
  await page.goto('/b/does-not-exist')
  await expect(page.getByRole('heading', { name: 'Restaurant not found' })).toBeVisible()
})

test('unknown route falls back to the SPA 404 page', async ({ page }) => {
  await page.goto('/definitely-not-a-page')
  await expect(page.getByRole('heading', { name: 'Page not found' })).toBeVisible()
})

test('staff login page renders', async ({ page }) => {
  await page.goto('/staff')
  await expect(page.getByRole('heading', { name: 'Staff sign in' })).toBeVisible()
  await expect(page.getByLabel('Shift code')).toBeVisible()
})

test('signed-out staff queue shows the sign-in prompt', async ({ page }) => {
  await page.goto('/staff/queue')
  await expect(page.getByRole('alert')).toHaveText('Sign in as staff or admin to continue.')
  const link = page.getByRole('link', { name: 'Staff sign in' })
  await expect(link).toBeVisible()
  await expect(link).toHaveAttribute('href', '/staff')
  await expect(page.getByRole('link', { name: 'Host log in' })).toHaveAttribute('href', '/login')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toHaveCount(0)
  await screenshot(page, 'live-staff-queue-signed-out.png')
})

test('signed-out staff menu manager shows the sign-in prompt', async ({ page }) => {
  await page.goto('/staff/menu')
  await expect(
    page.getByRole('heading', { name: 'Staff sign in required' }),
  ).toBeVisible()
  await expect(page.getByRole('alert')).toHaveText('Sign in as staff or admin to continue.')
  const link = page.getByRole('link', { name: 'Staff sign in' })
  await expect(link).toBeVisible()
  await expect(link).toHaveAttribute('href', '/staff')
  await expect(page.getByRole('link', { name: 'Host log in' })).toHaveAttribute('href', '/login')
  await screenshot(page, 'live-staff-menu-signed-out.png')
})

test('fresh guest orders page shows the empty state', async ({ page }) => {
  await page.addInitScript(() => {
    localStorage.setItem('homebar_guest_token', crypto.randomUUID())
  })
  await page.goto('/b/demo-bar/orders')
  await expect(page.getByRole('heading', { name: 'Your orders' })).toBeVisible()
  await expect(page.getByText('The Home Bar')).toBeVisible()
  await expect(page.getByText('No orders yet')).toBeVisible()
  const backLink = page.getByRole('link', { name: 'Back to menu' })
  await expect(backLink).toBeVisible()
  await expect(backLink).toHaveAttribute('href', '/b/demo-bar')
  await expect(page.locator('.order-card')).toHaveCount(0)
  await screenshot(page, 'live-guest-orders-empty.png')
})
