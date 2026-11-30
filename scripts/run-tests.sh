#!/usr/bin/env bash
# run-tests.sh — run the repository's Python test suite.
#
# Usage: ./scripts/run-tests.sh [-v]
#
# The suite uses only the standard library (unittest), so it runs on the macOS
# runner, on Linux and on a phone-hosted shell without installing anything.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

command -v python3 >/dev/null 2>&1 || { echo "ERROR (tests): python3 is required." >&2; exit 2; }

exec python3 -m unittest discover -s tests -t . "$@"
