#!/usr/bin/env bash
# select-xcode.sh — Select the newest installed Xcode 26.x on a macOS runner.
#
# Usage: ./scripts/select-xcode.sh [MAJOR]
#   MAJOR defaults to 26. The script looks for /Applications/Xcode_26.*.app,
#   picks the highest version, selects it with xcode-select, and prints the
#   exact version. It fails loudly (with a listing of installed Xcodes) if
#   no matching Xcode exists — a missing Xcode must never silently fall
#   back to an older default, because App Store Connect rejects builds
#   made with Xcode < 26 since 28 April 2026.
#
# This script only runs on macOS. On any other OS it exits with a clear
# error instead of pretending to work.
set -euo pipefail

MAJOR="${1:-26}"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "ERROR: select-xcode.sh runs on macOS only (this machine is $(uname -s))." >&2
  echo "Xcode exists only on macOS. Run this on a GitHub Actions macOS runner." >&2
  exit 1
fi

# Find all installed Xcode_<MAJOR>.*.app bundles, newest first.
# A while-read loop rather than `mapfile`: macOS still ships bash 3.2, which
# has no mapfile, and this script must run under either bash.
candidates=()
while IFS= read -r candidate; do
  [[ -n "${candidate}" ]] && candidates+=("${candidate}")
done < <(ls -d /Applications/Xcode_"${MAJOR}".*.app 2>/dev/null | sort -V -r || true)

if [[ "${#candidates[@]}" -eq 0 ]]; then
  echo "ERROR: No Xcode ${MAJOR}.x found in /Applications." >&2
  echo "Installed Xcode versions on this runner:" >&2
  ls -d /Applications/Xcode_*.app 2>/dev/null || echo "  (none found)" >&2
  echo "Check the runner image readme in actions/runner-images —" >&2
  echo "the installed versions change as GitHub updates the images." >&2
  exit 1
fi

SELECTED="${candidates[0]}"
echo "Selecting Xcode: ${SELECTED}"
sudo xcode-select -s "${SELECTED}"
xcodebuild -version

# Guard: the selected Xcode must actually be major version $MAJOR.
VERSION="$(xcodebuild -version | head -n 1 | awk '{print $2}')"
case "${VERSION}" in
  "${MAJOR}."*) ;;
  *)
    echo "ERROR: Selected Xcode is ${VERSION}, expected ${MAJOR}.x." >&2
    exit 1
    ;;
esac

echo "Xcode ${VERSION} selected successfully."
