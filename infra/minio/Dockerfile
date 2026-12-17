FROM golang:1.26.11-alpine AS build
COPY infra/versions.env /tmp/versions.env
RUN tr -d '\r' < /tmp/versions.env > /tmp/versions.sh \
    && . /tmp/versions.sh && CGO_ENABLED=0 GOTOOLCHAIN=local GOBIN=/out \
    go install "github.com/minio/minio@${MINIO_IMAGE_TAG}" \
    && CGO_ENABLED=0 GOTOOLCHAIN=local GOBIN=/out \
    go install github.com/minio/mc@RELEASE.2025-08-13T08-35-41Z \
    && go clean -cache -modcache

FROM alpine:3.22.8@sha256:49340b346798875b5592e5d420241f2f9cfba5f47e62ebb1446a1b34734e898f
# Correctifs de sécurité Alpine publiés depuis la construction de l’image de base (contrôle Trivy de la CI).
RUN apk upgrade --no-cache
COPY --from=build /out/minio /out/mc /usr/local/bin/
COPY --chmod=755 infra/minio/entrypoint.sh /usr/local/bin/start-minio
COPY infra/minio/lakehouse-policy.json /etc/minio/lakehouse-policy.json
COPY infra/minio/policies/ /etc/minio/policies/
RUN addgroup -S -g 10001 minio && adduser -S -u 10001 -G minio minio && mkdir /data && chown minio:minio /data
USER minio
EXPOSE 9000 9001
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=12 \
    CMD test -f /tmp/market-minio-ready && wget -q -O /dev/null http://127.0.0.1:9000/minio/health/ready
ENTRYPOINT ["/usr/local/bin/start-minio"]
