#!/bin/sh
set -eu

case "${1:-}" in
  assets)
    rm -f /tmp/ready
    mkdir -p /data/runtime/bin /data/coder /data/bootstrap /data/offload /workspaces /caches
    chown 1000:1000 /data/coder /data/bootstrap /workspaces /caches
    chmod 700 /data/bootstrap /data/offload
    cp /usr/local/bin/kopia /data/runtime/bin/kopia.tmp
    chmod 755 /data/runtime/bin/kopia.tmp
    mv -f /data/runtime/bin/kopia.tmp /data/runtime/bin/kopia
    touch /tmp/ready
    while :; do sleep 3600; done
    ;;
  server)
    exec /bin/sh /opt/coder-platform/bootstrap/server.sh
    ;;
  bootstrap)
    exec python3 /opt/coder-platform/bootstrap/bootstrap.py
    ;;
  offload)
    exec python3 /opt/coder-platform/template/offload.py scan --binary /usr/local/bin/kopia
    ;;
  *)
    echo 'Usage: coder-platform [assets|server|bootstrap|offload]' >&2
    exit 2
    ;;
esac
