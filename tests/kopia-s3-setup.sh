#!/usr/bin/env bash
# Use a private network and disposable S3 storage.
set -euo pipefail

image=${1:?custom Coder runtime image required}
scratch=$(mktemp -d)
fixture="coder-kopia-s3-$$"
cleanup() {
  result=$?
  if [[ $result != 0 ]]; then
    docker logs "$fixture-worker" 2>&1 || true
    docker logs "$fixture" 2>&1 || true
  fi
  docker rm -fv "$fixture-worker" "$fixture" >/dev/null 2>&1 || true
  docker network rm "$fixture" >/dev/null 2>&1 || true
  docker run --rm --network none --entrypoint /bin/sh -v "$scratch:/scratch" "$image" -ec 'rm -rf /scratch/offload'
  rm -rf "$scratch"
}
trap cleanup EXIT

mkdir "$scratch"/{certs,offload}
openssl req -x509 -nodes -newkey rsa:2048 -days 1 -subj '/CN=s3' \
  -addext 'subjectAltName=DNS:s3,DNS:localhost' \
  -keyout "$scratch/certs/private.key" -out "$scratch/certs/public.crt" >/dev/null 2>&1
docker network create "$fixture" >/dev/null
docker run -d --name "$fixture" --network "$fixture" --network-alias s3 \
  -p 127.0.0.1::9000 -v "$scratch/certs:/certs:ro" \
  -e S3_IGNORE_SUBDOMAIN_BUCKETNAME=true --entrypoint moto_server \
  motoserver/moto:5.1.19@sha256:1bba01d147a15d14a5816b69ee6d346ba04bd43baab4a3a27a55c368ecc2bb90 -H 0.0.0.0 -p 9000 -c /certs/public.crt -k /certs/private.key >/dev/null
endpoint="https://localhost:$(docker port "$fixture" 9000/tcp | cut -d: -f2)"
for attempt in {1..30}; do
  if curl -fsS --cacert "$scratch/certs/public.crt" -o /dev/null "$endpoint/"; then break; fi
  [[ $attempt != 30 ]]
  sleep 1
done
curl -fsS --cacert "$scratch/certs/public.crt" --aws-sigv4 'aws:amz:us-east-1:s3' \
  --user 'pilot-access:pilot-disposable-secret' -X PUT "$endpoint/pilot-archives"
docker run -d --name "$fixture-worker" --network "$fixture" \
  -v "$scratch/offload:/offload" -v "$scratch/certs/public.crt:/pilot-ca.crt:ro" \
  -e SSL_CERT_FILE=/pilot-ca.crt -e CODER_URL=http://unused.invalid \
  -e CODER_DEV_OFFLOAD_ENABLED=false -e CODER_DEV_OFFLOAD_S3_CREATE=true \
  -e CODER_DEV_OFFLOAD_S3_BUCKET=pilot-archives -e CODER_DEV_OFFLOAD_S3_PREFIX=workspace-archive \
  -e CODER_DEV_OFFLOAD_S3_ENDPOINT=s3:9000 -e CODER_DEV_OFFLOAD_S3_REGION=us-east-1 \
  -e CODER_DEV_OFFLOAD_S3_ACCESS_KEY=pilot-access -e CODER_DEV_OFFLOAD_S3_SECRET_KEY=pilot-disposable-secret \
  -e CODER_DEV_OFFLOAD_S3_PASSWORD=pilot-kopia-password "$image" offload >/dev/null
for attempt in {1..30}; do
  if docker logs "$fixture-worker" 2>&1 | grep -q 'Kopia S3 repository is ready'; then break; fi
  [[ $attempt != 30 ]]
  sleep 1
done

# A separate process must be able to use the persisted connection without form credentials.
docker run --rm --network "$fixture" --entrypoint /bin/sh \
  -v "$scratch/offload:/offload" -v "$scratch/certs/public.crt:/pilot-ca.crt:ro" \
  -e SSL_CERT_FILE=/pilot-ca.crt "$image" -ec '
    test "$(stat -c %a /offload/password)" = 600
    test "$(stat -c %a /offload/repository.config)" = 600
    export KOPIA_CONFIG_PATH=/offload/repository.config KOPIA_CACHE_DIRECTORY=/tmp/cache KOPIA_LOG_DIR=/tmp/log
    export KOPIA_PASSWORD="$(cat /offload/password)"
    mkdir /tmp/pilot-data
    printf "S3 test\n" > /tmp/pilot-data/fixture
    kopia snapshot create --json /tmp/pilot-data >/tmp/snapshot.json
    object=$(python3 -c "import json; print(json.load(open(\"/tmp/snapshot.json\"))[\"rootEntry\"][\"obj\"])")
    kopia snapshot restore "$object" /tmp/recovered
    grep -qx "S3 test" /tmp/recovered/fixture
  '
