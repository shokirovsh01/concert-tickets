-- Ожидаемый результат: ни одной строки.
SELECT b.id, b.status, count(p.id) AS sales
FROM bookings b LEFT JOIN payments p ON p.booking_id=b.id AND p.state='succeeded'
GROUP BY b.id HAVING count(p.id) <> (b.status='paid')::int;

SELECT id FROM payments
WHERE state IN ('processing','succeeded','refund_pending','refunded') AND payment_id IS NULL;
