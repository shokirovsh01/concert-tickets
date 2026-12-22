-- Журнал платежей. Выполняется при старте, повторный запуск безопасен.
-- Состояния:
--   queued          решение оплатить сохранено, запрос провайдеру ещё не отправляли
--   unknown         запрос отправлен или вот-вот уйдёт, ответа нет
--   processing      провайдер принял платёж
--   succeeded       деньги списаны и бронь продана
--   failed          списания не было
--   refund_pending  деньги списаны, но билет выдать нельзя, нужен возврат
--   refunded        провайдер подтвердил возврат
CREATE TABLE IF NOT EXISTS payments (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- Каскад очищает журнал в транзакции /test/reset вместе с бронями.
    booking_id uuid NOT NULL REFERENCES bookings(id) ON DELETE CASCADE,
    amount integer NOT NULL,
    state text NOT NULL CHECK (state IN ('queued','unknown','processing',
        'succeeded','failed','refund_pending','refunded')),
    payment_id text UNIQUE,
    -- Платёж, о котором сообщил провайдер, а мы его не создавали.
    extra boolean NOT NULL DEFAULT false,
    tries integer NOT NULL DEFAULT 0,
    -- Время следующего шага. Оно же аренда задачи: после сбоя её подхватят позже.
    next_action_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE INDEX IF NOT EXISTS payments_booking ON payments(booking_id);

-- Одна активная попытка на бронь, даже если код ошибётся.
CREATE UNIQUE INDEX IF NOT EXISTS payments_one_active ON payments(booking_id)
    WHERE state IN ('queued','unknown','processing') AND NOT extra;

-- Одна засчитанная оплата на бронь.
CREATE UNIQUE INDEX IF NOT EXISTS payments_one_sale ON payments(booking_id)
    WHERE state = 'succeeded';

CREATE INDEX IF NOT EXISTS payments_due ON payments(next_action_at)
    WHERE state IN ('queued','unknown','processing','refund_pending');
