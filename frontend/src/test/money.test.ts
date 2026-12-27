import { describe, expect, it } from 'vitest'
import { paymentStatusLabel } from '../money'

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
