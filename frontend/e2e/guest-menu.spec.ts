import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('guest menu shows the seeded demo bar grouped by category', async ({ page }) => {
  await page.goto('/b/demo-bar')

  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByText('Cocktails, cold beer, good company')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Classics' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Beer & Wine' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Zero Proof' })).toBeVisible()

  const negroni = page.getByRole('listitem').filter({ hasText: 'Negroni' })
  await expect(negroni).toBeVisible()
  await expect(negroni).toContainText('$12.00')

  const lager = page.getByRole('listitem').filter({ hasText: 'House Lager' })
  await expect(lager).toBeVisible()
  await expect(lager).toContainText('Sold out')

  const water = page.getByRole('listitem').filter({ hasText: 'Sparkling Water' })
  await expect(water).toBeVisible()
  await expect(water).toContainText('Free')

  const cart = page.getByRole('button', { name: 'Cart' })
  await expect(cart).toBeVisible()
  await expect(cart).toBeDisabled()

  await screenshot(page, 'guest-menu.png')
})

test('guest menu shows not found for an unknown bar', async ({ page }) => {
  await page.goto('/b/does-not-exist')

  await expect(page.getByRole('heading', { name: 'Restaurant not found' })).toBeVisible()
  await expect(page.locator('main p')).toHaveText(
    "We couldn't find a restaurant at this link. Check the link for typos, or use Back to Opentap.",
  )
  const backLink = page.getByRole('link', { name: 'Back to Opentap' })
  await expect(backLink).toBeVisible()
  await expect(backLink).toHaveAttribute('href', '/')
  await screenshot(page, 'guest-menu-not-found.png')

  await backLink.click()
  await expect(page).toHaveURL('/')
  await expect(page.getByRole('heading', { name: 'Opentap' })).toBeVisible()
})

test('guest menu accepts a mixed-case bar slug', async ({ page }) => {
  await page.goto('/b/Demo-Bar')

  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Classics' })).toBeVisible()
  const negroni = page.getByRole('listitem').filter({ hasText: 'Negroni' })
  await expect(negroni).toContainText('$12.00')
  await screenshot(page, 'guest-menu-mixed-case.png')
})

test('guest menu shows an empty state for a bar with no drinks', async ({ page }) => {
  await page.route('**/api/bars/empty-bar', (route) =>
    route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify({
        bar: {
          slug: 'empty-bar',
          name: 'Empty Bar',
          tagline: '',
          currency: 'USD',
          payments_enabled: false,
        },
        categories: [],
        drinks: [],
      }),
    }),
  )

  await page.goto('/b/empty-bar')

  await expect(page.getByRole('heading', { name: 'Empty Bar' })).toBeVisible()
  await expect(page.getByText('No menu items yet — check back soon.')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Classics' })).toHaveCount(0)
  await expect(page.getByRole('button', { name: /^Cart/ })).toHaveCount(0)
  await screenshot(page, 'guest-menu-empty.png')
})

test('guest menu recovers from a load error with Retry', async ({ page }) => {
  let failLoads = true
  await page.route('**/api/bars/demo-bar', (route) => {
    if (failLoads) {
      return route.abort()
    }
    return route.continue()
  })

  await page.goto('/b/demo-bar')

  await expect(page.getByRole('heading', { name: 'Could not load menu' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Back to Opentap' })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Retry' })).toBeVisible()
  await screenshot(page, 'guest-menu-retry-error.png')

  failLoads = false
  await page.getByRole('button', { name: 'Retry' }).click()

  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Classics' })).toBeVisible()
  await expect(page.getByRole('listitem').filter({ hasText: 'Negroni' })).toBeVisible()
  await screenshot(page, 'guest-menu-retry-recovered.png')
})

test('guest menu error state offers a way back', async ({ page }) => {
  await page.route('**/api/bars/demo-bar', (route) => route.abort())
  await page.goto('/b/demo-bar')

  await expect(page.getByRole('heading', { name: 'Could not load menu' })).toBeVisible()
  const backLink = page.getByRole('link', { name: 'Back to Opentap' })
  await expect(backLink).toBeVisible()
  await expect(backLink).toHaveAttribute('href', '/')
  await screenshot(page, 'guest-menu-error.png')
})
