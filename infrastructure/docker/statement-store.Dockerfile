# Dev/CI only: upstream's security release is source-only. Verify the dereferenced tag,
# download dependencies through Go's authenticated module/checksum mechanism, never
# pull a stale image or bypass anonymous-access checks to get tests running.
FROM golang:1.25.8-bookworm AS build
WORKDIR /src
RUN git init -q && git remote add origin https://github.com/minio/minio.git \
 && git fetch --quiet --depth=1 origin refs/tags/RELEASE.2025-10-15T17-29-55Z \
 && git checkout --quiet --detach FETCH_HEAD \
 && test "$(git rev-parse HEAD)" = "9e49d5e7a648f00e26f2246f4dc28e6b07f8c84a"
RUN --mount=type=cache,target=/go/pkg/mod --mount=type=cache,target=/root/.cache/go-build \
 go mod download && go mod verify && CGO_ENABLED=0 go build -p 2 -trimpath -buildvcs=false \
 -ldflags="-s -w -X github.com/minio/minio/cmd.ReleaseTag=RELEASE.2025-10-15T17-29-55Z" -o /out/minio .
FROM alpine:3.22
RUN addgroup -g 10001 finora && adduser -D -u 10001 -G finora finora && mkdir -p /data && chown 10001:10001 /data
COPY --from=build /out/minio /usr/local/bin/minio
COPY --from=build /src/LICENSE /usr/share/licenses/minio/LICENSE
COPY infrastructure/docker/start-statement-store.sh /usr/local/bin/start-store
USER 10001:10001
ENTRYPOINT ["/bin/sh", "/usr/local/bin/start-store"]
CMD ["server", "/data"]

