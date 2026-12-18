#!/usr/bin/env bash
# Run only on a disposable Docker daemon or one without Coder's fixed volumes.
set -euo pipefail

image=${1:?custom Coder runtime image required}
scratch=$(mktemp -d)
prefix="coder-offload-pilot-$$"
network="$prefix"
for volume in coder-dev-workspaces coder-dev-caches; do
  if docker volume inspect "$volume" >/dev/null 2>&1; then
    echo "$volume already exists. Use a disposable Docker daemon." >&2
    exit 1
  fi
done
created_volumes=()
cleanup() {
  result=$?
  if [[ $result != 0 ]]; then
    for service in coder offload; do docker logs "$prefix-$service" 2>&1 || true; done
    [[ -z "${uuid:-}" ]] || docker logs "coder-dev-$uuid-storage" 2>&1 || true
    for log in "$scratch"/*.log; do [[ ! -f "$log" ]] || tail -35 "$log"; done
  fi
  if [[ -n "${uuid:-}" ]]; then
    docker rm -fv "coder-dev-$uuid" "coder-dev-$uuid-storage" >/dev/null 2>&1 || true
  fi
  docker rm -fv "$prefix-offload" "$prefix-coder" "$prefix-db" >/dev/null 2>&1 || true
  for volume in "${created_volumes[@]}"; do docker volume rm "$volume" >/dev/null 2>&1 || true; done
  docker network rm "$network" >/dev/null 2>&1 || true
  # Coder writes as UID 1000 and Kopia writes as root. The hosted runner
  # cannot clean those files from the host without matching ownership.
  docker run --rm --network none --entrypoint /bin/sh -v "$scratch:/scratch" "$image" -ec 'rm -rf /scratch/data'
  rm -rf "$scratch"
  exit "$result"
}
trap cleanup EXIT

for volume in coder-dev-workspaces coder-dev-caches; do
  docker volume create "$volume" >/dev/null
  created_volumes+=("$volume")
done
docker network create "$network" >/dev/null
data="$scratch/data"
mkdir -p "$data"/{coder,runtime,bootstrap,offload}
port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1",0)); print(s.getsockname()[1])')
agent_host=${PILOT_HOST:-$(docker network inspect bridge --format '{{(index .IPAM.Config 0).Gateway}}')}
export CODER_URL="http://127.0.0.1:$port"
export CODER_CONFIG_DIR="$scratch/cli"
docker run -d --name "$prefix-db" --network "$network" --network-alias postgres \
  -e POSTGRES_DB=coder -e POSTGRES_USER=coder -e POSTGRES_PASSWORD=pilot-disposable-db \
  postgres:17.11-bookworm >/dev/null
for attempt in {1..30}; do
  if docker exec "$prefix-db" pg_isready -U coder -d coder >/dev/null 2>&1; then break; fi
  [[ $attempt != 30 ]]
  sleep 1
done
docker run --rm --entrypoint /bin/sh -v "$data/bootstrap:/state" -v "$data/offload:/offload" "$image" -ec '
  umask 077
  printf "%s\n" "{\"workspace_ready\":true}" > /state/state.json
  chown 1000:1000 /state/state.json
  printf "%s\n" pilot-kopia-password > /offload/password
  export KOPIA_CONFIG_PATH=/offload/repository.config KOPIA_PASSWORD=pilot-kopia-password
  kopia repository create filesystem --path /offload/repository
' > "$scratch/kopia.log" 2>&1
docker run -d --name "$prefix-coder" --network "$network" --network-alias coder \
  -p "${PILOT_BIND:-0.0.0.0}:$port:7080" -v /var/run/docker.sock:/var/run/docker.sock \
  -v "$data/coder:/home/coder" -v "$data/runtime:/runtime" -v "$data/bootstrap:/state" \
  -v coder-dev-workspaces:/workspaces -v coder-dev-caches:/caches \
  -e CODER_HTTP_ADDRESS=0.0.0.0:7080 -e "CODER_ACCESS_URL=http://$agent_host:$port" \
  -e 'CODER_PG_CONNECTION_URL=postgres://coder:pilot-disposable-db@postgres:5432/coder?sslmode=disable' \
  -e CODER_TELEMETRY_ENABLE=false -e CODER_UPDATE_CHECK=false -e "CODER_DEV_DATA_ROOT=$data" \
  -e CODER_DEV_ADMIN_USERNAME=pilot -e CODER_DEV_ADMIN_EMAIL=pilot@example.test \
  -e CODER_DEV_ADMIN_PASSWORD=disposable-pilot-password "$image" server >/dev/null
wait_ready() {
  local attempt
  for attempt in {1..100}; do
    if docker exec "$prefix-coder" test -f /tmp/ready 2>/dev/null &&
       curl -fsS "$CODER_URL/healthz" >/dev/null 2>&1; then return; fi
    sleep 2
  done
  return 1
}
wait_ready
user='{"email":"pilot@example.test","password":"disposable-pilot-password"}'
CODER_SESSION_TOKEN=$(curl -fsS -H 'Content-Type: application/json' --data "$user" "$CODER_URL/api/v2/users/login" | jq -er .session_token)
export CODER_SESSION_TOKEN
if [[ -z "${CODER_BIN:-}" ]]; then
  CODER_BIN="$scratch/coder"
  docker cp "$prefix-coder:/opt/coder" "$CODER_BIN"
fi
"$CODER_BIN" create archive-pilot --yes --template general-development --use-parameter-defaults \
  --parameter docker_development=false --parameter ai_agents=false --parameter offload_inactive=true >"$scratch/create.log" 2>&1
uuid=$("$CODER_BIN" list -o json | jq -er '.[] | select(.name=="archive-pilot") | .id')
"$CODER_BIN" ssh archive-pilot -- bash -s <<'DATA'
set -eu
cd /workspaces
git init -q
printf 'committed\n' > fixture
git add fixture
git -c user.email=pilot@example.test -c user.name=Pilot commit -qm fixture
printf 'local change\n' > fixture
ln fixture hardlink
ln -s fixture link
umask 077
printf 'private\n' > "$HOME/.pilot"
DATA
"$CODER_BIN" stop archive-pilot --yes >"$scratch/stop.log" 2>&1
docker exec "$prefix-db" psql -v ON_ERROR_STOP=1 -U coder -d coder -c "
  UPDATE workspaces SET last_used_at = NOW() - INTERVAL '2 hours' WHERE id = '$uuid';
  UPDATE provisioner_jobs SET completed_at = NOW() - INTERVAL '2 hours' WHERE id =
  (SELECT job_id FROM workspace_builds WHERE workspace_id = '$uuid' ORDER BY build_number DESC LIMIT 1);
" >/dev/null
docker run -d --name "$prefix-offload" --network "$network" \
  -v "$data/bootstrap:/bootstrap:ro" -v "$data/offload:/offload" -v coder-dev-workspaces:/persistent \
  -e CODER_URL=http://coder:7080 -e CODER_DEV_OFFLOAD_ENABLED=true -e CODER_DEV_OFFLOAD_IDLE_HOURS=1 \
  "$image" offload >/dev/null
for attempt in {1..50}; do
  if docker logs "$prefix-offload" 2>&1 | grep -q "Offloaded workspace $uuid"; then break; fi
  [[ $attempt != 50 ]]
  sleep 2
done
docker exec "$prefix-offload" /bin/sh -ec '
  test ! -e "/persistent/$1/home"
  test ! -e "/persistent/$1/source"
  test -s "/offload/state/$1/archive.json"
  mv /offload/repository /offload/repository.unavailable
' sh "$uuid"
if "$CODER_BIN" start archive-pilot --yes >"$scratch/outage.log" 2>&1; then
  echo 'Workspace unexpectedly started without its archive.' >&2
  exit 1
fi
grep -q 'Workspace storage preparation failed' "$scratch/outage.log"
if docker inspect "coder-dev-$uuid" >/dev/null 2>&1; then exit 1; fi
docker exec "$prefix-offload" mv /offload/repository.unavailable /offload/repository
"$CODER_BIN" start archive-pilot --yes >"$scratch/restore.log" 2>&1
"$CODER_BIN" ssh archive-pilot -- bash -s <<'VERIFY'
set -eu
cd /workspaces
test "$(git show HEAD:fixture)" = committed
test "$(cat fixture)" = 'local change'
test "$(stat -c %i fixture)" = "$(stat -c %i hardlink)"
test "$(readlink link)" = fixture
test "$(stat -c '%u:%g:%a' "$HOME/.pilot")" = '1000:1000:600'
test "$(cat "$HOME/.pilot")" = private
VERIFY
"$CODER_BIN" list -o json | jq -e --arg uuid "$uuid" 'length == 1 and any(.[]; .id == $uuid and .latest_build.status == "running")'
# Verify normal server shutdown keeps the API alive for the workspace stop build.
docker stop --time 120 "$prefix-coder" >/dev/null
test "$(docker inspect --format '{{.State.ExitCode}}' "$prefix-coder")" = 0
if docker inspect "coder-dev-$uuid" >/dev/null 2>&1; then
  echo 'Coder exited before destroying its running workspace container.' >&2
  exit 1
fi
docker run --rm --network none --entrypoint /bin/sh -v "$data/bootstrap:/state:ro" "$image" \
  -ec 'python3 -c "$1" "$2"' sh \
  'import json, sys; record = json.load(open("/state/lifecycle.json"))["workspaces"][sys.argv[1]]; assert record["stop_build_id"]' "$uuid"
docker start "$prefix-coder" >/dev/null
wait_ready
"$CODER_BIN" ssh archive-pilot -- bash -s <<'RESUMED'
set -eu
test "$(cat /workspaces/fixture)" = 'local change'
test "$(cat "$HOME/.pilot")" = private
RESUMED
"$CODER_BIN" list -o json | jq -e --arg uuid "$uuid" 'length == 1 and any(.[]; .id == $uuid and .latest_build.status == "running")'
