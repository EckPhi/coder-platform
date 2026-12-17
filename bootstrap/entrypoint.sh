#!/bin/sh
set -eu

case "${1:-}" in
  server)
    exec /bin/sh /opt/coder-platform/bootstrap/server.sh
    ;;
  bootstrap)
    mkdir -p /state /workspaces /caches /offload
    chown 1000:1000 /state /workspaces /caches
    chmod 700 /state /offload
    exec su -p -s /bin/bash coder -c 'exec python3 /opt/coder-platform/bootstrap/bootstrap.py'
    ;;
  offload)
    exec python3 /opt/coder-platform/template/offload.py scan --binary /usr/local/bin/kopia
    ;;
  *)
    echo 'Usage: coder-platform [server|bootstrap|offload]' >&2
    exit 2
    ;;
esac
