#!/usr/bin/env bash
# select-xcode.sh - Select the newest installed Xcode 26.x on a macOS runner.
#
# Usage: ./scripts/select-xcode.sh [MAJOR]
set -euo pipefail

MAJOR="${1:-26}"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "ERROR: select-xcode.sh runs on macOS only (this machine is $(uname -s))." >&2
  exit 1
fi

candidates=()
while IFS= read -r candidate; do
  [[ -n "${candidate}" ]] && candidates+=("${candidate}")
done < <(ls -d /Applications/Xcode_"${MAJOR}".*.app 2>/dev/null | sort -V -r || true)

if [[ "${#candidates[@]}" -eq 0 ]]; then
  echo "ERROR: No Xcode ${MAJOR}.x found in /Applications." >&2
  ls -d /Applications/Xcode_*.app 2>/dev/null || echo "  (none found)" >&2
  exit 1
fi

SELECTED="${candidates[0]}"
echo "Selecting Xcode: ${SELECTED}"
sudo xcode-select -s "${SELECTED}"

# Capture the whole output once. Piping `xcodebuild -version` into `head`
# closes the pipe early, and Xcode 26 xcodebuild aborts with
# NSFileHandleOperationException (Broken pipe, exit 134) when that happens.
XCODEBUILD_VERSION="$(xcodebuild -version)"
printf '%s\n' "${XCODEBUILD_VERSION}"

VERSION="$(printf '%s\n' "${XCODEBUILD_VERSION}" | awk 'NR==1{print $2}')"
if [[ -z "${VERSION}" ]]; then
  echo "ERROR: could not read a version from xcodebuild -version." >&2
  exit 1
fi

case "${VERSION}" in
  "${MAJOR}."*) ;;
  *)
    echo "ERROR: Selected Xcode is ${VERSION}, expected ${MAJOR}.x." >&2
    exit 1
    ;;
esac

echo "Xcode ${VERSION} selected successfully."
