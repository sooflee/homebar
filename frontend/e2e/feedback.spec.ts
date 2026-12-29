import { expect, test } from '@playwright/test'

import { screenshot } from './helpers'

test('guest can send feedback from the menu and see the entry point on orders', async ({
  page,
}) => {
  await page.goto('/b/demo-bar')
  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()

  const trigger = page.getByRole('button', { name: 'Send feedback' })
  await expect(trigger).toBeVisible()
  await trigger.click()

  await expect(page.getByRole('dialog')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Send feedback' })).toBeVisible()

  await page.getByLabel('Type').selectOption('idea')
  await page.getByLabel('Message').fill('Please add a cider')
  const send = page.getByRole('button', { name: 'Send', exact: true })
  await expect(send).toBeEnabled()
  await send.click()

  await expect(page.getByRole('dialog').getByRole('status')).toHaveText(
    'Thanks — your feedback was sent.',
  )
  await screenshot(page, 'feedback-guest-sent.png')

  await page.getByRole('button', { name: 'Close' }).click()
  await expect(page.getByRole('dialog')).toHaveCount(0)

  await page.getByRole('link', { name: 'My orders' }).click()
  await expect(page).toHaveURL('/b/demo-bar/orders')
  await expect(page.getByRole('button', { name: 'Send feedback' })).toBeVisible()
  await screenshot(page, 'feedback-guest-orders.png')
})

test('staff can send feedback from the queue page', async ({ page }) => {
  const login = await page.request.post('/api/staff/session', {
    data: { code: 'DEMO-2345-6789' },
  })
  expect(login.status()).toBe(200)

  await page.goto('/staff/queue')
  await expect(page.getByRole('heading', { name: 'Order queue' })).toBeVisible()

  await page.getByRole('button', { name: 'Send feedback' }).click()
  await expect(page.getByRole('dialog')).toBeVisible()
  await page.getByLabel('Message').fill('Queue cards are great')
  await expect(page.getByRole('button', { name: 'Send', exact: true })).toBeEnabled()
  await page.getByRole('button', { name: 'Send', exact: true }).click()

  await expect(page.getByRole('dialog').getByRole('status')).toHaveText(
    'Thanks — your feedback was sent.',
  )
  await screenshot(page, 'feedback-staff-sent.png')
})

test('signed-out staff queue does not show the feedback control', async ({ page }) => {
  await page.goto('/staff/queue')
  await expect(page.getByText('Sign in as staff or admin to continue.')).toBeVisible()
  await expect(page.getByRole('button', { name: 'Send feedback' })).toHaveCount(0)
})

test('feedback shows an inline error when the request fails', async ({ page }) => {
  await page.route('**/api/bars/demo-bar/feedback', async (route) => {
    await route.fulfill({
      status: 500,
      contentType: 'application/json',
      body: JSON.stringify({ detail: 'Server error' }),
    })
  })

  await page.goto('/b/demo-bar')
  await page.getByRole('button', { name: 'Send feedback' }).click()
  await expect(page.getByRole('button', { name: 'Send', exact: true })).toBeDisabled()
  await page.getByLabel('Message').fill('Please add a cider')
  await page.getByRole('button', { name: 'Send', exact: true }).click()

  await expect(page.getByRole('alert')).toHaveText(
    'Could not send feedback. Please try again.',
  )
  await expect(page.getByLabel('Message')).toHaveValue('Please add a cider')
  await screenshot(page, 'feedback-error.png')
})
