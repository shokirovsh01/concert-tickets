-- Выполняется при старте, повторный запуск безопасен. Суммы в целых сомони.
CREATE TABLE IF NOT EXISTS accounts (
    id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    login text NOT NULL UNIQUE,
    password_hash text NOT NULL,
    balance bigint NOT NULL DEFAULT 0 CHECK (balance >= 0),
    failed_logins integer NOT NULL DEFAULT 0,
    locked_until timestamptz,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

-- В базе только хеш ключа: утечка таблицы не даёт войти в чужой кошелёк.
CREATE TABLE IF NOT EXISTS sessions (
    token_hash bytea PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
    expires_at timestamptz NOT NULL
);

-- Согласие владельца оплатить одну конкретную бронь. Действует до её конца.
CREATE TABLE IF NOT EXISTS approvals (
    order_id uuid PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES accounts(id),
    seat_id integer NOT NULL,
    expires_at timestamptz NOT NULL
);

CREATE TABLE IF NOT EXISTS payments (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    payment_id text NOT NULL UNIQUE DEFAULT 'w-' || gen_random_uuid(),
    order_id uuid NOT NULL,
    amount bigint NOT NULL CHECK (amount > 0),
    status text NOT NULL DEFAULT 'processing'
        CHECK (status IN ('processing','succeeded','failed','refunded')),
    reason text,
    account_id uuid REFERENCES accounts(id),
    seat_id integer,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    CHECK (status NOT IN ('succeeded','refunded') OR account_id IS NOT NULL)
);
CREATE INDEX IF NOT EXISTS payments_order ON payments(order_id, id);
CREATE INDEX IF NOT EXISTS payments_waiting ON payments(expires_at) WHERE status = 'processing';
-- Второго списания за ту же бронь не будет, даже если код ошибётся.
CREATE UNIQUE INDEX IF NOT EXISTS payments_one_live ON payments(order_id)
    WHERE status IN ('processing','succeeded');

-- История. Баланс счёта всегда равен сумме его строк.
CREATE TABLE IF NOT EXISTS transactions (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    account_id uuid NOT NULL REFERENCES accounts(id),
    kind text NOT NULL CHECK (kind IN ('topup','charge','refund')),
    amount bigint NOT NULL,
    balance_after bigint NOT NULL,
    payment_id text REFERENCES payments(payment_id),
    request_id uuid,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((kind = 'charge') = (amount < 0) AND amount <> 0),
    CHECK ((kind = 'topup') = (payment_id IS NULL)),
    UNIQUE (payment_id, kind),
    UNIQUE (account_id, request_id)
);
CREATE INDEX IF NOT EXISTS transactions_history ON transactions(account_id, id DESC);

-- Очередь уведомлений. Строка появляется в одной транзакции с движением денег.
CREATE TABLE IF NOT EXISTS webhooks (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    payment_id text NOT NULL REFERENCES payments(payment_id),
    status text NOT NULL,
    tries integer NOT NULL DEFAULT 0,
    next_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    done_at timestamptz,
    last_result text,
    UNIQUE (payment_id, status)
);
CREATE INDEX IF NOT EXISTS webhooks_due ON webhooks(next_at) WHERE done_at IS NULL;
