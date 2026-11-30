#!/usr/bin/env bash
# select-xcode.sh - select the newest installed Xcode for the major version.
# Usage: ./scripts/select-xcode.sh [MAJOR]   (MAJOR defaults to 26)
set -euo pipefail

MAJOR="${1:-26}"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "ERROR: select-xcode.sh runs on macOS only." >&2
  exit 1
fi

SELECTED="$(ls -d /Applications/Xcode_${MAJOR}.*.app 2>/dev/null | sort -V | tail -n 1 || true)"
if [[ -z "${SELECTED}" ]]; then
  echo "ERROR: No Xcode ${MAJOR}.x found in /Applications. Installed:" >&2
  ls -d /Applications/Xcode*.app 2>/dev/null >&2 || echo "  (none found)" >&2
  exit 1
fi

echo "Selecting Xcode: ${SELECTED}"
sudo xcode-select -s "${SELECTED}"

# awk reads all of the input, so xcodebuild never hits a closed pipe and never
# aborts with a Broken pipe exception (exit 134).
VERSION="$(xcodebuild -version | awk 'NR==1{print $2}')"
echo "Xcode ${VERSION}"

if [[ -z "${VERSION}" ]]; then
  echo "ERROR: could not read a version from xcodebuild -version." >&2
  exit 1
fi

case "${VERSION}" in
  ${MAJOR}.*) ;;
  *)
    echo "ERROR: Selected Xcode is ${VERSION}, expected ${MAJOR}.x." >&2
    exit 1
    ;;
esac

echo "Xcode ${VERSION} selected successfully."
