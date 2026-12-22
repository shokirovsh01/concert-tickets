-- Expected result: no rows.
SELECT seat_id, count(*) AS owners
FROM bookings
WHERE status='paid' OR (status='held' AND expires_at>statement_timestamp())
GROUP BY seat_id HAVING count(*)>1;

SELECT b.id FROM bookings b LEFT JOIN seats s ON s.id=b.seat_id
WHERE s.id IS NULL OR b.expires_at IS NULL;

SELECT id FROM seats WHERE id<1 OR id>(SELECT count(*) FROM seats);
