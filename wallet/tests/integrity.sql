-- Каждая строка ответа — нарушение. Пустой ответ означает, что деньги сходятся.
SELECT 'balance differs from history', a.id::text
FROM accounts a LEFT JOIN transactions t ON t.account_id=a.id
GROUP BY a.id HAVING a.balance <> coalesce(sum(t.amount), 0);

SELECT 'payment status differs from money', p.payment_id
FROM payments p LEFT JOIN transactions t USING (payment_id)
GROUP BY p.payment_id, p.status, p.amount
HAVING coalesce(sum(t.amount), 0) <> CASE WHEN p.status='succeeded' THEN -p.amount ELSE 0 END;

SELECT 'more than one paid payment for an order', order_id::text
FROM payments WHERE status='succeeded' GROUP BY order_id HAVING count(*) > 1;

SELECT 'final payment without webhook', p.payment_id
FROM payments p LEFT JOIN webhooks w ON w.payment_id=p.payment_id AND w.status=p.status
WHERE p.status <> 'processing' AND w.id IS NULL;
