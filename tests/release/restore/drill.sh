#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../../.."
docker compose version >/dev/null
python3 tests/release/restore/drill.py
