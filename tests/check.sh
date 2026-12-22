#!/bin/sh
# Isolated Compose project. No writes to the development database.
set -eu
cd "$(dirname "$0")/.."
export POSTGRES_PASSWORD=$(openssl rand -hex 24)
export TEAM_TOKEN=$(openssl rand -hex 32)
export DATABASE_URL="postgresql://postgres:$POSTGRES_PASSWORD@db:5432/postgres"
project="ticketcheck$(openssl rand -hex 6)"
dc() {
    docker compose --env-file .env.example -p "$project" -f tests/compose.yml "$@"
}
trap 'dc stop' EXIT
dc up -d --build --wait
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
dc up -d --wait api
dc exec -T api python -c '
import json, sys, urllib.request
row=json.load(urllib.request.urlopen("http://127.0.0.1:8000/bookings/"+sys.argv[1]))
assert row["id"]==sys.argv[1] and row["status"]=="held" and row["seat_id"]==15
print("Recovery passed", row)
' "$saved"
issues=$(query < tests/integrity.sql)
test -z "$issues" || { echo "$issues"; exit 1; }
dc exec -T api python - < tests/bookings.py
