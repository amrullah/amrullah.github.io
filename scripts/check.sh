#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

HUGO_BIN="${HUGO_BIN:-hugo}"

python3 tools/generate_site.py
"$HUGO_BIN" --source site --gc --minify --panicOnWarning --cleanDestinationDir
python3 tools/validate_site.py
