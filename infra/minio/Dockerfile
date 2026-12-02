FROM golang:1.24.8-alpine AS build
COPY infra/versions.env /tmp/versions.env
RUN tr -d '\r' < /tmp/versions.env > /tmp/versions.sh \
    && . /tmp/versions.sh && CGO_ENABLED=0 GOTOOLCHAIN=local GOBIN=/out \
    go install "github.com/minio/minio@${MINIO_IMAGE_TAG}" \
    && go clean -cache -modcache

FROM alpine:3.22.2
COPY --from=build /out/minio /usr/local/bin/minio
COPY --chmod=755 infra/minio/entrypoint.sh /usr/local/bin/start-minio
RUN addgroup -S minio && adduser -S -G minio minio && mkdir /data && chown minio:minio /data
USER minio
EXPOSE 9000 9001
HEALTHCHECK --interval=5s --timeout=3s --start-period=10s --retries=12 \
    CMD wget -q -O /dev/null http://127.0.0.1:9000/minio/health/ready || exit 1
ENTRYPOINT ["/usr/local/bin/start-minio"]
