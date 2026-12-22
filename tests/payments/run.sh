#!/bin/sh
# Все проверки оплаты в одноразовом окружении. Рабочую базу не трогает.
#   sh tests/payments/run.sh        тесты и docker kill
#   sh tests/payments/run.sh k6     только нагрузка k6
set -eu
cd "$(dirname "$0")/../.."
export POSTGRES_PASSWORD=$(openssl rand -hex 24)
export TEAM_TOKEN=$(openssl rand -hex 32)
export DATABASE_URL="postgresql://postgres:$POSTGRES_PASSWORD@db:5432/postgres"
project="paycheck$(openssl rand -hex 6)"
dc() {
    docker compose --env-file .env.example -p "$project" -f tests/payments/compose.yml "$@"
}
trap 'code=$?; [ $code = 0 ] || dc logs --tail 60 api || true; dc down -v --timeout 3 >/dev/null 2>&1; exit $code' EXIT
dc up -d --build --wait --wait-timeout 120 api provider
if [ "${1:-}" = k6 ]; then
    for file in booking expiry pay; do dc run --rm k6 run --quiet "/load/$file.js"; done
    exit 0
fi
dc run --rm tests python -m pytest -q -p no:cacheprovider tests/payments
saved=$(dc run --rm -T tests python -m tests.payments.crash before)
dc kill -s SIGKILL api
dc up -d --wait --wait-timeout 60 api
dc run --rm -T tests python -m tests.payments.crash after "$saved"
dc exec -T db psql -XAtq -v ON_ERROR_STOP=1 -U postgres < tests/payments/integrity.sql | {
    ! grep . || { echo "Integrity check failed"; exit 1; }
}
echo "Payment checks passed"
