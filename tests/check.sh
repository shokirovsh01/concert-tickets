#!/bin/sh
# Isolated Compose project. No writes to the development database.
set -eu
case ${1:-all} in
    all|300) ;;
    *) echo "Usage: sh tests/check.sh [300]" >&2; exit 2 ;;
esac
cd "$(dirname "$0")/.."
export POSTGRES_PASSWORD=$(openssl rand -hex 24)
export TEAM_TOKEN=$(openssl rand -hex 32)
export DATABASE_URL="postgresql://postgres:$POSTGRES_PASSWORD@db:5432/postgres"
suffix=$(openssl rand -hex 6)
project="ticketcheck${suffix}"
dc() {
    if [ -n "${SSL_CERT_FILE:-}" ] && [ -f "$SSL_CERT_FILE" ]; then
        set -- -f tests/compose.ca.yml "$@"
    fi
    docker compose --env-file .env.example -p "$project" -f tests/compose.yml "$@"
}
# Only the disposable, randomly named Compose project is torn down.
test -z "$(dc ps -a -q)"
trap 'dc down --timeout 5' EXIT
dc up -d --build --wait --wait-timeout 90
run_guest_load() {
    dc exec -T -e "RITM_TEST_PROJECT=$project" api python - < tests/guests_300.py
}
if [ "${1:-all}" = 300 ]; then
    run_guest_load
    exit 0
fi
dc exec -T api python - <<'PY'
from urllib.request import urlopen
from pathlib import Path

for url, path in [
    ("/", "index.html"),
    ("/static/booking.js", "static/booking.js"),
    ("/static/base.css", "static/base.css"),
    ("/static/concert.css", "static/concert.css"),
    ("/static/impulse.webp", "static/impulse.webp"),
    ("/static/oswald-cyrillic-700-normal.woff2", "static/oswald-cyrillic-700-normal.woff2"),
    ("/static/stage.js", "static/stage.js"),
    ("/static/three.min.js", "static/three.min.js"),
    ("/wallet", "index.html"),
]:
    with urlopen("http://127.0.0.1:8000" + url, timeout=5) as response:
        assert response.status == 200 and response.read() == (Path("app") / path).read_bytes()
for step in ("seat", "code", "paste", "topup", "pay", "paid"):
    path = f"static/guide/{step}.png"
    with urlopen("http://127.0.0.1:8000/" + path, timeout=5) as response:
        assert response.headers.get_content_type() == "image/png"
        assert response.read() == (Path("app") / path).read_bytes()
print("Frontend and static assets passed")
PY
dc exec -T api python - < tests/load.py
dc exec -T api python - < tests/transitions.py
query() {
    dc exec -T db psql -XAtq -v ON_ERROR_STOP=1 -U postgres "$@"
}
saved=$(query -c "SELECT id FROM bookings WHERE seat_id=15 AND status='held'")
test -n "$saved"
dc exec -T api python -c '
from urllib.request import urlopen
while True:
    urlopen("http://127.0.0.1:8000/seats").read()
' >/dev/null 2>&1 &
worker=$!
sleep 1
kill -0 "$worker"
dc kill -s SIGKILL api
wait "$worker" || true
dc up -d --wait --wait-timeout 90 api
dc exec -T api python -c '
import json, sys, urllib.request
row=json.load(urllib.request.urlopen("http://127.0.0.1:8000/bookings/"+sys.argv[1]))
assert row["id"]==sys.argv[1] and row["status"]=="held" and row["seat_id"]==15
print("Recovery passed", row)
' "$saved"
issues=$(query < tests/integrity.sql)
test -z "$issues" || { echo "$issues"; exit 1; }
dc exec -T api python - < tests/bookings.py
dc exec -T api python - < tests/rental.py
dc exec -T api python - < tests/guest_checkout.py
run_guest_load
