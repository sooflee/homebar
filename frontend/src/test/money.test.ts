import { describe, expect, it } from 'vitest'
import {
  currencyExponent,
  formatMoney,
  formatMoneyAmount,
  formatMoneyInput,
  formatPaymentState,
  normalizeMoneyMode,
  parseMoneyToMinorUnits,
  paymentStateLabel,
  paymentStatusLabel,
} from '../money'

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

describe('money modes', () => {
  it('defaults to legacy_100 display, parsing, and input formatting', () => {
    expect(formatMoney(500, 'JPY')).toBe('¥5')
    expect(formatMoneyAmount(500, 'JPY', { mode: 'legacy_100' })).toBe('¥5')
    expect(parseMoneyToMinorUnits('12.50', 'USD')).toBe(1250)
    expect(parseMoneyToMinorUnits('5', 'JPY', { mode: 'legacy_100' })).toBe(500)
    expect(formatMoneyInput(1200, 'USD')).toBe('12')
  })

  it('uses the currency exponent allowlist in minor_units mode', () => {
    expect(formatMoney(500, 'JPY', { mode: 'minor_units' })).toBe('¥500')
    expect(formatMoney(500, 'KRW', { mode: 'minor_units' })).toBe('₩500')
    expect(formatMoney(500, 'USD', { mode: 'minor_units' })).toBe('$5.00')
    expect(formatMoney(0, 'JPY', { mode: 'minor_units' })).toBe('Free')
    expect(parseMoneyToMinorUnits('500', 'JPY', { mode: 'minor_units' })).toBe(500)
    expect(parseMoneyToMinorUnits('500', 'KRW', { mode: 'minor_units' })).toBe(500)
    expect(parseMoneyToMinorUnits('5.00', 'USD', { mode: 'minor_units' })).toBe(500)
    expect(formatMoneyInput(500, 'JPY', { mode: 'minor_units' })).toBe('500')
    expect(formatMoneyInput(500, 'KRW', { mode: 'minor_units' })).toBe('500')
    expect(formatMoneyInput(500, 'USD', { mode: 'minor_units' })).toBe('5')
  })

  it('rejects invalid price input', () => {
    expect(parseMoneyToMinorUnits('', 'USD', { mode: 'minor_units' })).toBeNull()
    expect(parseMoneyToMinorUnits('-1', 'USD', { mode: 'minor_units' })).toBeNull()
    expect(parseMoneyToMinorUnits('abc', 'USD', { mode: 'minor_units' })).toBeNull()
  })

  it('resolves missing or unknown persisted modes to legacy_100', () => {
    expect(normalizeMoneyMode(null)).toBe('legacy_100')
    expect(normalizeMoneyMode(undefined)).toBe('legacy_100')
    expect(normalizeMoneyMode('unknown')).toBe('legacy_100')
    expect(normalizeMoneyMode('minor_units')).toBe('minor_units')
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

describe('currencyExponent and payment state labels', () => {
  it('resolves allowlisted exponents and rejects unsupported currencies', () => {
    expect(currencyExponent('jpy')).toBe(0)
    expect(currencyExponent('KRW')).toBe(0)
    expect(currencyExponent('USD')).toBe(2)
    expect(currencyExponent('CHF')).toBeNull()
  })

  it('formats payment session states for staff/admin views', () => {
    expect(formatPaymentState('open')).toBe('Open')
    expect(formatPaymentState('processing')).toBe('Processing')
    expect(formatPaymentState('cancelled')).toBe('Cancelled')
    expect(paymentStateLabel('processing')).toBe('Payment state: Processing')
    expect(paymentStateLabel('unexpected')).toBe('Payment state: unexpected')
  })
})
