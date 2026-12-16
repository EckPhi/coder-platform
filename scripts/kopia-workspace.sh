#!/usr/bin/env bash
# Manual archive and side-by-side restore. The source mount should be read-only.
set -euo pipefail

usage() {
  printf '%s\n' "Usage: $0 CONTAINER backup [--stopped]" \
    "       $0 CONTAINER archive WORKSPACE_UUID --stopped" \
    "       $0 CONTAINER restore ROOT_OBJECT_ID [WORKSPACE_UUID]" >&2
  exit 2
}

[[ $# -ge 2 && "$1" =~ ^[[:alnum:]][[:alnum:]_.-]*$ ]] || usage
container=$1
action=$2
shift 2
uuid_pattern='^[[:xdigit:]]{8}-[[:xdigit:]]{4}-[[:xdigit:]]{4}-[[:xdigit:]]{4}-[[:xdigit:]]{12}$'
kopia() { docker exec "$container" kopia "$@"; }
snapshot() {
  local manifest
  manifest=$(kopia snapshot create --json --fail-fast --force-disable-actions "$@") || return
  if ! jq -e '(.id | type == "string" and length > 0) and
              (.rootEntry.summ.numFailed == 0) and
              ((.rootEntry.summ.numIgnoredErrors // 0) == 0) and
              (.incomplete == null)' <<< "$manifest" >/dev/null; then
    printf '%s\n' 'Kopia did not report a complete snapshot without read errors.' >&2
    return 1
  fi
  printf '%s\n' "$manifest"
}

case "$action" in
  backup)
    [[ $# -eq 0 || ( $# -eq 1 && "$1" == --stopped ) ]] || usage
    if [[ $# -eq 0 ]]; then
      printf '%s\n' 'Taking a live backup. Files may come from different points in time.' >&2
    fi
    snapshot /data/workspaces
    ;;
  archive)
    [[ $# -eq 2 && "$1" =~ $uuid_pattern && "$2" == --stopped ]] || usage
    source_path="/data/workspaces/$1"
    docker exec "$container" test -d "$source_path/home"
    docker exec "$container" test -d "$source_path/source"
    snapshot --pin="coder-workspace-$1" "$source_path"
    ;;
  restore)
    [[ $# -ge 1 && $# -le 2 && "$1" =~ ^k[[:xdigit:]]+$ ]] || usage
    object_id=$1
    if [[ $# -eq 2 ]]; then
      [[ "$2" =~ $uuid_pattern ]] || usage
      object_id="$object_id/$2"
    fi
    destination=$(docker exec -u 0 "$container" mktemp -d /restore/coder-recovery.XXXXXXXX)
    printf 'Staging restore in %s:%s\n' "$container" "$destination/workspace" >&2
    docker exec -u 0 "$container" kopia snapshot restore "$object_id" "$destination/workspace" \
      --no-ignore-permission-errors --no-overwrite-files --no-overwrite-directories \
      --no-overwrite-symlinks --write-files-atomically >&2
    docker exec -u 0 "$container" test -d "$destination/workspace/home"
    docker exec -u 0 "$container" test -d "$destination/workspace/source"
    printf '%s\n' "$destination/workspace"
    ;;
  *) usage ;;
esac
