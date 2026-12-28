// Payment seam: while `bars.payments_enabled = 0`, orders default to
// `payment_status = 'not_required'` and no pay button is shown. When a payment provider
// (e.g. Stripe Checkout/PaymentIntents or tap-to-pay) is added in Phase 3, checkout UI
// should render only when `payments_enabled` is true, orders start `unpaid`, and
// webhooks/staff move them to `paid`/`comped`/`void`. No provider code or secrets belong in
// the frontend today.

export type PaymentStatus = 'not_required' | 'unpaid' | 'paid' | 'comped' | 'void'

export type MoneyMode = 'legacy_100' | 'minor_units'

export type MoneyOptions = { mode?: MoneyMode }

// Phase 3 supported currency exponent allowlist (ADR 0025).
const CURRENCY_EXPONENTS: Record<string, number> = {
  JPY: 0,
  KRW: 0,
  USD: 2,
  EUR: 2,
  GBP: 2,
  CAD: 2,
  AUD: 2,
  NZD: 2,
}

export function normalizeMoneyMode(value: unknown): MoneyMode {
  return value === 'minor_units' ? 'minor_units' : 'legacy_100'
}

export function currencyExponent(currency: string): number | null {
  const code = typeof currency === 'string' ? currency.toUpperCase() : ''
  return Object.prototype.hasOwnProperty.call(CURRENCY_EXPONENTS, code)
    ? CURRENCY_EXPONENTS[code]
    : null
}

function resolveExponent(currency: string, mode: MoneyMode): number {
  if (mode !== 'minor_units') return 2
  return currencyExponent(currency) ?? 2
}

function isAllowlisted(currency: string, mode: MoneyMode): boolean {
  return mode === 'minor_units' && currencyExponent(currency) !== null
}

export function formatMoneyAmount(
  cents: number,
  currency: string,
  options: MoneyOptions = {},
): string {
  const mode = normalizeMoneyMode(options.mode ?? 'legacy_100')
  const exponent = resolveExponent(currency, mode)
  const value = cents / 10 ** exponent
  try {
    const formatter =
      mode === 'minor_units'
        ? {
            style: 'currency' as const,
            currency,
            minimumFractionDigits: exponent,
            maximumFractionDigits: exponent,
          }
        : { style: 'currency' as const, currency }
    return new Intl.NumberFormat('en-US', formatter).format(value)
  } catch {
    return `${currency} ${value.toFixed(exponent)}`
  }
}

export function formatMoney(
  cents: number,
  currency: string,
  options: MoneyOptions = {},
): string {
  if (cents === 0) {
    return 'Free'
  }
  return formatMoneyAmount(cents, currency, options)
}

export function parseMoneyToMinorUnits(
  value: string | number,
  currency: string,
  options: MoneyOptions = {},
): number | null {
  const text = typeof value === 'number' ? String(value) : value.trim()
  if (text === '' || !/^(?:\d+\.?\d*|\.\d+)$/.test(text)) {
    return null
  }
  const major = Number(text)
  if (!Number.isFinite(major) || major < 0) {
    return null
  }
  const mode = normalizeMoneyMode(options.mode ?? 'legacy_100')
  const exponent = resolveExponent(currency, mode)
  const minor = Math.round(major * 10 ** exponent)
  return Number.isFinite(minor) ? minor : null
}

export function formatMoneyInput(
  cents: number,
  currency: string,
  options: MoneyOptions = {},
): string {
  const mode = normalizeMoneyMode(options.mode ?? 'legacy_100')
  const exponent = resolveExponent(currency, mode)
  return String(cents / 10 ** exponent)
}

export function moneyInputStep(currency: string, options: MoneyOptions = {}): string {
  const mode = normalizeMoneyMode(options.mode ?? 'legacy_100')
  return mode === 'minor_units' &&
    isAllowlisted(currency, mode) &&
    resolveExponent(currency, mode) === 0
    ? '1'
    : '0.01'
}

const PAYMENT_STATUS_LABELS: Record<PaymentStatus, string> = {
  not_required: 'Not required',
  unpaid: 'Unpaid',
  paid: 'Paid',
  comped: 'Comp',
  void: 'Void',
}

export function formatPaymentStatus(status: PaymentStatus): string {
  return PAYMENT_STATUS_LABELS[status]
}

export function paymentStatusLabel(status: string): string {
  const label = Object.prototype.hasOwnProperty.call(PAYMENT_STATUS_LABELS, status)
    ? PAYMENT_STATUS_LABELS[status as PaymentStatus]
    : status
  return `Payment: ${label}`
}

const PAYMENT_STATE_LABELS: Record<string, string> = {
  creating: 'Creating',
  open: 'Open',
  processing: 'Processing',
  succeeded: 'Succeeded',
  failed: 'Failed',
  expired: 'Expired',
  cancelled: 'Cancelled',
}

export function formatPaymentState(state: string): string {
  return Object.prototype.hasOwnProperty.call(PAYMENT_STATE_LABELS, state)
    ? PAYMENT_STATE_LABELS[state]
    : state
}

export function paymentStateLabel(state: string): string {
  return `Payment state: ${formatPaymentState(state)}`
}

