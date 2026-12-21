export function formatPrice(priceCents: number, currency: string): string {
  if (priceCents === 0) {
    return 'Free'
  }
  try {
    return new Intl.NumberFormat('en-US', { style: 'currency', currency }).format(
      priceCents / 100,
    )
  } catch {
    return `${currency} ${(priceCents / 100).toFixed(2)}`
  }
}
