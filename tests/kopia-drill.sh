#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
image=$(awk '$1 == "FROM" && $2 ~ /^kopia\/kopia:/ {print $2; exit}' Dockerfile)
suffix="coder-kopia-drill-$$-$RANDOM"
source_volume="$suffix-source"
state_volume="$suffix-state"
recovered_volume="$suffix-recovered"
container="$suffix"
uuid=5cca9e57-b9b9-4fed-b5ff-4d3bd71fe169
source_path="/data/workspaces/$uuid"
cleanup() {
  docker rm -f "$container" >/dev/null 2>&1 || true
  docker volume rm "$source_volume" "$state_volume" "$recovered_volume" >/dev/null 2>&1 || true
}
trap cleanup EXIT

docker volume create "$source_volume" >/dev/null
docker volume create "$state_volume" >/dev/null
docker volume create "$recovered_volume" >/dev/null
docker run --rm --user 0:0 -v "$source_volume:/data/workspaces" \
  --entrypoint /bin/sh "$image" -ec '
    mkdir -p "$1/home" "$1/source/.git"
    printf "%s\n" "uncommitted source" > "$1/source/dirty.txt"
    printf "%s\n" "ref: refs/heads/main" > "$1/source/.git/HEAD"
    printf "%s\n" "private fixture" > "$1/home/.env"
    touch "$1/.bind-migration-complete"
    chmod 600 "$1/home/.env"
    chown -R 1000:1000 "$1"
    ln -s dirty.txt "$1/source/link"
  ' sh "$source_path"
docker run -d --name "$container" --network none --user 0:0 \
  -e KOPIA_PASSWORD=disposable-ci-test -e KOPIA_CONFIG_PATH=/restore/kopia.config \
  -e KOPIA_CACHE_DIRECTORY=/restore/cache -e KOPIA_LOG_DIR=/restore/logs \
  -v "$source_volume:/data/workspaces:ro" -v "$state_volume:/restore" \
  -v "$recovered_volume:/recovered" \
  --entrypoint /bin/sh "$image" -c 'exec sleep 3600' >/dev/null
docker exec "$container" kopia repository create filesystem --path /restore/repository

backup=$(scripts/kopia-workspace.sh "$container" backup --stopped)
backup_root=$(jq -er 'select(.incomplete == null) | .rootEntry.obj' <<< "$backup")
archive=$(scripts/kopia-workspace.sh "$container" archive "$uuid" --stopped)
archive_root=$(jq -er --arg pin "coder-workspace-$uuid" \
  'select(.incomplete == null and (.pins | index($pin))) | .rootEntry.obj' <<< "$archive")

for manifest in "$backup" "$archive"; do
  snapshot_id=$(jq -er '.id' <<< "$manifest")
  docker exec "$container" kopia snapshot verify --verify-files-percent=100 "$snapshot_id"
done

for snapshot in backup archive; do
  if [[ "$snapshot" == backup ]]; then
    staged=$(scripts/kopia-workspace.sh "$container" restore "$backup_root" "$uuid")
  else
    staged=$(scripts/kopia-workspace.sh "$container" restore "$archive_root")
  fi
  docker exec "$container" sh -ec '
    cmp "$1/source/dirty.txt" "$2/source/dirty.txt"
    cmp "$1/source/.git/HEAD" "$2/source/.git/HEAD"
    cmp "$1/home/.env" "$2/home/.env"
    test "$(stat -c "%u:%g:%a" "$2/home/.env")" = 1000:1000:600
    test "$(readlink "$2/source/link")" = dirty.txt
    test -f "$2/.bind-migration-complete"
  ' sh "$source_path" "$staged"
done

# Exercise recovery into a new volume, then mount it without the original source.
docker exec "$container" cp -a "$staged" "/recovered/$uuid"
docker run --rm --user 1000:1000 \
  --mount "type=volume,source=$recovered_volume,target=/workspace,volume-subpath=$uuid" \
  --entrypoint /bin/sh "$image" -ec '
    test "$(cat /workspace/source/dirty.txt)" = "uncommitted source"
    test "$(cat /workspace/home/.env)" = "private fixture"
    test "$(readlink /workspace/source/link)" = dirty.txt
    test -f /workspace/.bind-migration-complete
  '
