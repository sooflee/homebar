-- 202612281300_issue-332_legacy_zero_total_fixup.sql — idempotent legacy zero-total
-- unpaid normalization (issue #332, ADR 0025 slice 3). No provider calls or secrets.
-- Pre-existing zero-total unpaid orders become paid, mirroring any #281 payments row and
-- appending exactly one paid payment_events row when absent.

UPDATE orders
SET payment_status = 'paid'
WHERE payment_status = 'unpaid' AND total_cents = 0;

UPDATE payments
SET status = 'paid',
    updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
WHERE status = 'unpaid'
  AND order_id IN (
      SELECT id FROM orders WHERE total_cents = 0 AND payment_status = 'paid'
  );

INSERT OR IGNORE INTO payment_events
    (id, bar_id, payment_id, status, actor_role, provider_event_id, created_at)
SELECT lower(hex(randomblob(16))), p.bar_id, p.id, 'paid', 'system', NULL,
       strftime('%Y-%m-%dT%H:%M:%SZ', 'now')
FROM payments p
WHERE p.status = 'paid'
  AND p.order_id IN (
      SELECT id FROM orders WHERE total_cents = 0 AND payment_status = 'paid'
  )
  AND NOT EXISTS (
      SELECT 1 FROM payment_events pe
      WHERE pe.payment_id = p.id AND pe.status = 'paid'
  );
