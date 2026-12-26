import { expect, test } from '@playwright/test'

import { formatMoney, formatPaymentStatus } from '../src/money'
import { screenshot } from './helpers'

test('formatMoney formats integer cents and free prices', () => {
  expect(formatMoney(1250, 'USD')).toBe('$12.50')
  expect(formatMoney(0, 'USD')).toBe('Free')
  expect(formatMoney(600, 'USD')).toBe('$6.00')
  expect(formatMoney(1250, 'not-a-currency')).toBe('not-a-currency 12.50')
})

test('formatPaymentStatus maps every payment status to its human label', () => {
  expect(formatPaymentStatus('not_required')).toBe('Not required')
  expect(formatPaymentStatus('unpaid')).toBe('Unpaid')
  expect(formatPaymentStatus('paid')).toBe('Paid')
  expect(formatPaymentStatus('comped')).toBe('Comp')
  expect(formatPaymentStatus('void')).toBe('Void')
})

test('guest menu shows prices without a pay button while payments are disabled', async ({
  page,
}) => {
  await page.goto('/b/demo-bar')

  await expect(page.getByRole('heading', { name: 'The Home Bar' })).toBeVisible()

  const negroni = page.getByRole('listitem').filter({ hasText: 'Negroni' })
  await expect(negroni).toContainText('$12.00')

  const water = page.getByRole('listitem').filter({ hasText: 'Sparkling Water' })
  await expect(water).toContainText('Free')

  const lager = page.getByRole('listitem').filter({ hasText: 'House Lager' })
  await expect(lager).toContainText('Sold out')

  await expect(page.getByRole('button', { name: /pay/i })).toHaveCount(0)

  await screenshot(page, 'guest-menu-no-pay.png')
})
