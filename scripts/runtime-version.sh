#!/usr/bin/env bash
set -euo pipefail
upstream=$(awk '$1 == "FROM" && $2 ~ /^ghcr.io\/coder\/coder:/ {sub(/@.*/, "", $2); sub(/^.*:/, "", $2); print $2}' Dockerfile)
[[ "$upstream" =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]
[[ "${GITHUB_RUN_NUMBER:?}" =~ ^[0-9]+$ ]]
printf '%s-platform.%s\n' "$upstream" "$GITHUB_RUN_NUMBER"
