#!/bin/sh
set -eu

case "${1:-}" in
  server)
    exec /bin/sh /opt/coder-platform/bootstrap/server.sh
    ;;
  offload)
    mkdir -p /offload
    chmod 700 /offload
    exec python3 /opt/coder-platform/template/offload.py scan --binary /usr/local/bin/kopia
    ;;
  *)
    echo 'Usage: coder-platform [server|offload]' >&2
    exit 2
    ;;
esac
