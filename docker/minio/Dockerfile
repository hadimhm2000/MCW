# MinIO stopped publishing community images on Docker Hub in late 2025, so we build the
# server from MinIO's own open-source code. Pin the release with MINIO_RELEASE.
FROM golang:1.24 AS build
ARG MINIO_RELEASE=RELEASE.2025-10-15T17-29-55Z
ENV CGO_ENABLED=0
RUN git clone --depth 1 --branch "${MINIO_RELEASE}" https://github.com/minio/minio.git /src
WORKDIR /src
RUN go build -trimpath -ldflags "-s -w" -o /out/minio .

# Plain Alpine: busybox already provides `wget` (health check) and `adduser`,
# and the base image ships CA certificates, so no package install is needed.
FROM alpine:3.20
RUN adduser -D -u 1000 minio && mkdir -p /data && chown minio:minio /data
COPY --from=build /out/minio /usr/local/bin/minio
USER minio
EXPOSE 9000 9001
ENTRYPOINT ["minio"]
CMD ["server", "/data", "--console-address", ":9001"]
