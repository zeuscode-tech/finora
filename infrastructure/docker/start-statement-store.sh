#!/bin/sh
# Local disposable service; files never enter image or Compose environment inspection.
set -eu
MINIO_ROOT_USER="$(cat /run/finora-store/access)"
MINIO_ROOT_PASSWORD="$(cat /run/finora-store/secret)"
export MINIO_ROOT_USER MINIO_ROOT_PASSWORD
exec /usr/local/bin/minio "$@"

