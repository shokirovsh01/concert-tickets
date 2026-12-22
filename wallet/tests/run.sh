#!/bin/sh
# Все проверки кошелька вместе с настоящим сервисом билетов из этого репозитория.
#   sh wallet/tests/run.sh
set -eu
cd "$(dirname "$0")/../.."
export POSTGRES_PASSWORD=$(openssl rand -hex 24)
export TEAM_TOKEN=$(openssl rand -hex 32)
project="walletcheck$(openssl rand -hex 6)"
dc() {
    docker compose --env-file .env.example -p "$project" -f wallet/tests/compose.yml "$@"
}
trap 'code=$?; [ $code = 0 ] || dc logs --tail 60 wallet tickets || true; dc down -v --rmi local --timeout 3 >/dev/null 2>&1; exit $code' EXIT
dc build
dc --profile tests build tests
dc up -d --wait --wait-timeout 120 wallet tickets
dc run --rm tests python -m pytest -v -p no:cacheprovider wallet_tests
saved=$(dc run --rm -T tests python -m wallet_tests.crash before)
# Кошелёк и его база умирают посреди 60 оплат, затем каждая должна пройти ровно один раз.
log=$(mktemp)
dc run --rm -T tests python -m wallet_tests.crash load "$saved" > "$log" 2>&1 &
load=$!
until grep -q started "$log"; do kill -0 "$load"; sleep 0.1; done
sleep 0.3
dc kill -s SIGKILL wallet wallet-db
wait "$load" || true
cat "$log"; rm -f "$log"
dc up -d --wait --wait-timeout 60 wallet tickets
dc run --rm -T tests python -m wallet_tests.crash after "$saved"
dc exec -T wallet-db psql -XAtq -v ON_ERROR_STOP=1 -U postgres < wallet/tests/integrity.sql | {
    ! grep . || { echo "Integrity check failed"; exit 1; }
}
echo "Wallet checks passed"
