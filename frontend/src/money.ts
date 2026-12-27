// Payment seam: while `bars.payments_enabled = 0`, orders default to
// `payment_status = 'not_required'` and no pay button is shown. When a payment provider
// (e.g. Stripe Checkout/PaymentIntents or tap-to-pay) is added in Phase 3, checkout UI
// should render only when `payments_enabled` is true, orders start `unpaid`, and
// webhooks/staff move them to `paid`/`comped`/`void`. No provider code or secrets belong in
// the frontend today.

export type PaymentStatus = 'not_required' | 'unpaid' | 'paid' | 'comped' | 'void'

export function formatMoneyAmount(cents: number, currency: string): string {
  try {
    return new Intl.NumberFormat('en-US', { style: 'currency', currency }).format(cents / 100)
  } catch {
    return `${currency} ${(cents / 100).toFixed(2)}`
  }
}

export function formatMoney(cents: number, currency: string): string {
  if (cents === 0) {
    return 'Free'
  }
  return formatMoneyAmount(cents, currency)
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

// Backwards-compatible alias for existing callers; prefer formatMoney for new code.
export const formatPrice = formatMoney
