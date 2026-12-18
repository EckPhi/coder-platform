# renovate: datasource=docker depName=kopia/kopia
FROM kopia/kopia:20261110.0.231742 AS kopia
# renovate: datasource=docker depName=ghcr.io/coder/coder
FROM ghcr.io/coder/coder:v2.36.6
USER 0:0
RUN apk add --no-cache python3 tar coreutils util-linux tini
COPY --from=kopia /bin/kopia /usr/local/bin/kopia
WORKDIR /opt/coder-platform
COPY bootstrap/ bootstrap/
COPY template/*.tf template/.terraform.lock.hcl template/image-lock.json template/storage-migrate.sh template/offload.py template/
ENV CODER_DEV_CLI=/opt/coder CODER_DEV_TEMPLATE_DIR=/opt/coder-platform/template \
    PYTHONPATH=/opt/coder-platform/bootstrap PYTHONDONTWRITEBYTECODE=1
ENTRYPOINT ["/sbin/tini", "--", "/bin/sh", "/opt/coder-platform/bootstrap/entrypoint.sh"]
CMD ["server"]
