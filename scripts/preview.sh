#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

python3 tools/generate_site.py

HUGO_BIN="${HUGO_BIN:-hugo}"
exec "$HUGO_BIN" server \
  --source site \
  --bind 127.0.0.1 \
  --port "${PORT:-1313}" \
  --disableFastRender

