import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('landing page shows Homebar and reaches the API', async ({ page }) => {
  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Homebar' })).toBeVisible()
  await expect(page.getByText('API and database are reachable.')).toBeVisible()
  await screenshot(page, 'landing.png')
})
