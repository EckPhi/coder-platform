#!/usr/bin/env bash
set -euo pipefail

test "$(id -u)" = 1000
for tool in git gh tmux gcc cmake ninja python3 uv node pnpm bun docker; do
  command -v "$tool" >/dev/null
done
docker compose version
for tool in codex claude opencode omnigent omp vibe; do
  if [[ "$2" == ai ]]; then
    "$tool" --version
  elif command -v "$tool" >/dev/null; then
    echo "$tool is present in the core image" >&2
    exit 1
  fi
done

case "$1" in
  general) ;;
  python)
    poetry --version
    uv venv --python /usr/local/bin/python3 /tmp/coder-smoke-venv
    /tmp/coder-smoke-venv/bin/python -c 'assert sum(range(4)) == 6'
    ;;
  rust)
    rustc --version
    cargo clippy --version
    rust-analyzer --version
    rustup target list --installed | grep -Fx wasm32-wasip2
    ;;
  flutter)
    flutter --version
    java -version
    ;;
  *) exit 2 ;;
esac
