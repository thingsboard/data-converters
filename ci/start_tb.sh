#!/usr/bin/env bash
# Starts a throwaway ThingsBoard (tb-node 4.4 + PostgreSQL) for the converter checks.
# On exit 0, TB answers on http://localhost:${TB_PORT} and tenant@thingsboard.org / tenant can log in.
set -uo pipefail

TB_IMAGE="${TB_IMAGE:-thingsboard/tb-node:4.4.1}"
TB_PORT="${TB_PORT:-8080}"
TB_URL="http://localhost:${TB_PORT}"
NETWORK=tb
INSTALL_LOG="$(mktemp)"

fail() {
  echo "ERROR: $*" >&2
  docker logs --tail 200 tb >&2 || true
  exit 1
}

# Polls a command until it succeeds; $1 timeout in seconds, $2 what is awaited, rest is the command.
wait_for() {
  local timeout=$1 what=$2 start=$SECONDS
  shift 2
  until "$@" >/dev/null 2>&1; do
    if (( SECONDS - start >= timeout )); then
      fail "timed out after ${timeout}s waiting for ${what}"
    fi
    sleep 3
  done
  echo "${what} ready after $((SECONDS - start))s"
}

http_ok() { curl -fsS --max-time 10 "$@"; }

docker rm -fv tb tb-postgres >/dev/null 2>&1 || true
docker network rm "$NETWORK" >/dev/null 2>&1 || true
docker network create "$NETWORK" >/dev/null || fail "cannot create network ${NETWORK}"

SYSADMIN_PASSWORD="$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)A1a"

TB_ENV=(
  -e SPRING_DATASOURCE_URL=jdbc:postgresql://tb-postgres:5432/thingsboard
  -e SPRING_DATASOURCE_USERNAME=postgres
  -e SPRING_DATASOURCE_PASSWORD=postgres
  -e TB_QUEUE_TYPE=in-memory
  -e NON_PRODUCTION_USE=true
)

docker run -d --name tb-postgres --network "$NETWORK" \
  -e POSTGRES_DB=thingsboard -e POSTGRES_PASSWORD=postgres \
  postgres:16 >/dev/null || fail "cannot start tb-postgres"
wait_for 60 "PostgreSQL" docker exec tb-postgres pg_isready -U postgres -d thingsboard

echo "Installing the ThingsBoard schema"
docker run --rm --name tb-install --network "$NETWORK" "${TB_ENV[@]}" -e INSTALL_TB=true \
  "$TB_IMAGE" >"${INSTALL_LOG}" 2>&1 || { tail -n 200 "${INSTALL_LOG}" >&2; fail "ThingsBoard install failed"; }

docker run -d --name tb --network "$NETWORK" -p "${TB_PORT}:8080" "${TB_ENV[@]}" \
  "$TB_IMAGE" >/dev/null || fail "cannot start tb"

wait_for 300 "ThingsBoard setup state" http_ok "${TB_URL}/api/noauth/setup/state"

http_ok -X POST "${TB_URL}/api/noauth/setup/complete" -H 'Content-Type: application/json' \
  -d "{\"email\":\"sysadmin@thingsboard.org\",\"password\":\"${SYSADMIN_PASSWORD}\",\"loadDemo\":true}" >/dev/null \
  || fail "setup/complete refused; setup/state: $(curl -sS "${TB_URL}/api/noauth/setup/state" 2>&1)"

wait_for 120 "demo tenant login" http_ok -X POST "${TB_URL}/api/auth/login" \
  -H 'Content-Type: application/json' -d '{"username":"tenant@thingsboard.org","password":"tenant"}'
