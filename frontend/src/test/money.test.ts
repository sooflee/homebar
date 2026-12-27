import { describe, expect, it } from 'vitest'
import { formatMoney, formatMoneyAmount, paymentStatusLabel } from '../money'

describe('formatMoneyAmount', () => {
  it('formats exact amounts including zero', () => {
    expect(formatMoneyAmount(0, 'USD')).toBe('$0.00')
    expect(formatMoneyAmount(1250, 'USD')).toBe('$12.50')
  })

  it('falls back to currency code plus amount for invalid currencies', () => {
    expect(formatMoneyAmount(0, 'NOTACURRENCY')).toBe('NOTACURRENCY 0.00')
    expect(formatMoneyAmount(1250, 'NOTACURRENCY')).toBe('NOTACURRENCY 12.50')
  })

  it('keeps formatMoney zero-to-Free behavior', () => {
    expect(formatMoney(0, 'USD')).toBe('Free')
    expect(formatMoney(1250, 'USD')).toBe('$12.50')
  })
})

describe('paymentStatusLabel', () => {
  it('maps every payment status with a Payment prefix', () => {
    expect(paymentStatusLabel('not_required')).toBe('Payment: Not required')
    expect(paymentStatusLabel('unpaid')).toBe('Payment: Unpaid')
    expect(paymentStatusLabel('paid')).toBe('Payment: Paid')
    expect(paymentStatusLabel('comped')).toBe('Payment: Comp')
    expect(paymentStatusLabel('void')).toBe('Payment: Void')
  })

  it('falls back to raw unknown status', () => {
    expect(paymentStatusLabel('refunded')).toBe('Payment: refunded')
  })
})
