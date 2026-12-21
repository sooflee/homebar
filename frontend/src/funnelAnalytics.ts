export type FunnelEvent = 'menu_viewed' | 'cart_opened' | 'order_placed' | 'orders_viewed'

type FunnelEventPayload = {
  event: FunnelEvent
  bar_slug?: string
}

export function trackFunnelEvent(event: FunnelEvent, barSlug?: string): void {
  const payload: FunnelEventPayload = { event }
  const slug = (barSlug ?? '').trim().slice(0, 100)
  if (slug) {
    payload.bar_slug = slug
  }

  try {
    const request = fetch('/api/bars/funnel-events', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      keepalive: true,
    })
    void request.catch(() => undefined)
  } catch {
    // Analytics must never block, delay, or break guest ordering.
  }
}
