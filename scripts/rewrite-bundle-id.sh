#!/usr/bin/env bash
# rewrite-bundle-id.sh — set the app's bundle identifier to the registered one.
#
# Usage:
#   ./scripts/rewrite-bundle-id.sh --app SLUG [--target DIR]
#   ./scripts/rewrite-bundle-id.sh --app SLUG --check
#   ./scripts/rewrite-bundle-id.sh --app SLUG --verify build/App.xcarchive
#
#   --target DIR    tree to rewrite (default: apps/<slug>/src, else "." for local apps)
#   --registry PATH registry file (default: apps/registry.json)
#   --check         report what would change; change nothing; exit 1 if work remains
#   --verify PATH   read the built .app's Info.plist from an .xcarchive or .ipa and
#                   fail unless CFBundleIdentifier equals the registered bundle_id
#
# Only these files may be rewritten (allow-list, not deny-list):
#   project.pbxproj, *.plist, *.xcconfig, export_presets.cfg, ProjectSettings.asset
# Resources, Swift sources, JSON, Markdown and binaries are never touched. A blind
# string replace across a repository corrupts unrelated data; this does not do that.
#
# Why not simply pass PRODUCT_BUNDLE_IDENTIFIER= to xcodebuild: that applies to the
# app target but not reliably to embedded frameworks, extensions or test hosts, and
# it hides a hard-coded identifier that resurfaces in the next lane. Rewriting the
# project and then verifying the built product is the only proof of the shipped IPA.
set -euo pipefail

fail() { echo "ERROR (rewrite-bundle-id): $*" >&2; exit 1; }
note() { echo "  $*"; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

SLUG=""
TARGET=""
REGISTRY="apps/registry.json"
MODE="rewrite"
VERIFY_PATH=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --app)      [[ $# -ge 2 ]] || fail "--app needs a value"; SLUG="$2"; shift 2 ;;
    --target)   [[ $# -ge 2 ]] || fail "--target needs a value"; TARGET="$2"; shift 2 ;;
    --registry) [[ $# -ge 2 ]] || fail "--registry needs a value"; REGISTRY="$2"; shift 2 ;;
    --check)    MODE="check"; shift ;;
    --verify)   [[ $# -ge 2 ]] || fail "--verify needs a path"; MODE="verify"; VERIFY_PATH="$2"; shift 2 ;;
    -h|--help)  sed -n '2,27p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *)          fail "unknown argument: $1 (run --help)" ;;
  esac
done
[[ -n "${SLUG}" ]] || fail "--app is required."
[[ -f "${REGISTRY}" ]] || fail "${REGISTRY} not found."
command -v python3 >/dev/null || fail "python3 is required."

IFS=$'\t' read -r MODE_REG OLD_ID NEW_ID B_TYPE < <(python3 - "${SLUG}" "${REGISTRY}" <<'PY'
import sys
sys.path.insert(0, "scripts")
import registry_lib

registry = registry_lib.load(sys.argv[2])
app = registry_lib.find(registry, sys.argv[1])
if app is None:
    print("MISSING\t\t\t")
    raise SystemExit(0)
view = registry_lib.normalise(app)
print("\t".join([view["source_mode"], view["bundle_id_original"], view["bundle_id"], view["build_type"]]))
PY
)
[[ "${MODE_REG}" != "MISSING" ]] || fail "app '${SLUG}' is not registered."
[[ -n "${NEW_ID}" ]] || fail "app '${SLUG}' has no identity.bundle_id."
[[ "${NEW_ID}" =~ ^[A-Za-z0-9-]+(\.[A-Za-z0-9_-]+)+$ ]] || fail "bundle_id '${NEW_ID}' is not reverse-DNS."

# --- verify mode: the authoritative check, run after archiving -----------------
if [[ "${MODE}" == "verify" ]]; then
  [[ -e "${VERIFY_PATH}" ]] || fail "no such path: ${VERIFY_PATH}"
  APP_DIR=""
  case "${VERIFY_PATH}" in
    *.ipa)
      TMP="$(mktemp -d)"
      trap 'rm -rf "${TMP}"' EXIT
      ABS="$(cd "$(dirname "${VERIFY_PATH}")" && pwd)/$(basename "${VERIFY_PATH}")"
      (cd "${TMP}" && unzip -q "${ABS}" 'Payload/*.app/Info.plist') || fail "cannot read Info.plist from ${VERIFY_PATH}"
      APP_DIR="$(find "${TMP}/Payload" -maxdepth 1 -name '*.app' -print -quit)"
      ;;
    *)
      APP_DIR="$(find "${VERIFY_PATH}/Products/Applications" -maxdepth 1 -name '*.app' -print -quit 2>/dev/null || true)"
      ;;
  esac
  [[ -n "${APP_DIR}" ]] || fail "no .app found in ${VERIFY_PATH}"
  ACTUAL="$(python3 - "${APP_DIR}/Info.plist" <<'PY'
import plistlib, sys
with open(sys.argv[1], "rb") as handle:
    print(plistlib.load(handle).get("CFBundleIdentifier", ""))
PY
)"
  if [[ "${ACTUAL}" != "${NEW_ID}" ]]; then
    fail "built app has CFBundleIdentifier '${ACTUAL}', expected '${NEW_ID}'. A bundle identifier is still overridden somewhere (search PRODUCT_BUNDLE_IDENTIFIER, INFOPLIST_KEY_CFBundleIdentifier, export_presets.cfg)."
  fi
  echo "Bundle identifier verified: ${ACTUAL}"
  exit 0
fi

if [[ -z "${TARGET}" ]]; then
  if [[ -d "apps/${SLUG}/src" ]] && [[ -n "$(find "apps/${SLUG}/src" -mindepth 1 -not -name '.gitkeep' -print -quit 2>/dev/null)" ]]; then
    TARGET="apps/${SLUG}/src"
  else
    TARGET="."
  fi
fi
[[ -d "${TARGET}" ]] || fail "target directory ${TARGET} does not exist."

# An app whose registered id already equals the original has nothing to
# rewrite. Running the rewrite anyway is a no-op, and its leftover self-check
# can only fail: the identifier legitimately remains in project.pbxproj.
if [[ -n "${OLD_ID}" && "${OLD_ID}" == "${NEW_ID}" ]]; then
  echo "=== rewrite-bundle-id: ${SLUG} ==="
  note "target: ${TARGET:-<auto>}"
  note "bundle id: ${NEW_ID} (nothing to rewrite)"
  exit 0
fi

echo "=== rewrite-bundle-id: ${SLUG} ==="
note "target: ${TARGET}"
note "bundle id: ${OLD_ID:-<unknown>} -> ${NEW_ID}"
note "build type: ${B_TYPE}"

# $1 = root, $2 = old id, $3 = new id, $4 = mode, $5 = build type
python3 - "${TARGET}" "${OLD_ID}" "${NEW_ID}" "${MODE}" "${B_TYPE}" <<'PY'
import os
import re
import sys

root, old_id, new_id, mode, build_type = sys.argv[1:6]

ALLOWED = re.compile(
    r'(^|/)(project\.pbxproj|Info\.plist|export_presets\.cfg|ProjectSettings\.asset)$'
    r'|(^|/)[^/]+\.xcconfig$'
    r'|(^|/)ios/[^/]+/[^/]+\.plist$'
)
SKIP_DIRS = {".git", ".build", "Pods", "DerivedData", "build", "node_modules",
             ".godot", "Library", "Temp", "obj"}


def candidates(ident):
    """Test bundles legitimately append a suffix to the app identifier."""
    if not ident:
        return []
    return [ident, ident + "Tests", ident + "UITests", ident + ".Tests", ident + ".UITests"]


olds = candidates(old_id)
changes = []

for base, dirs, files in os.walk(root):
    dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
    for name in files:
        path = os.path.join(base, name)
        rel = os.path.relpath(path, root)
        if not ALLOWED.search(rel):
            continue
        try:
            with open(path, encoding="utf-8") as handle:
                text = handle.read()
        except (UnicodeDecodeError, OSError):
            continue
        original = text
        for old in olds:
            if old and old in text:
                suffix = old[len(old_id):] if old_id and old.startswith(old_id) else ""
                text = text.replace(old, new_id + suffix)
        # Xcode 13+ generated keys store the identifier here instead.
        text = re.sub(r'(INFOPLIST_KEY_CFBundleIdentifier\s*=\s*")[^"]+(")',
                      lambda match: match.group(1) + new_id + match.group(2), text)
        if text != original:
            changes.append(rel)
            if mode == "rewrite":
                with open(path, "w", encoding="utf-8") as handle:
                    handle.write(text)

# Godot: the bundle identifier lives in the iOS export preset.
if build_type == "godot":
    preset = os.path.join(root, "export_presets.cfg")
    if os.path.exists(preset):
        with open(preset, encoding="utf-8") as handle:
            text = handle.read()
        new = re.sub(r'(?m)^(application/bundle_identifier=).*$',
                     lambda match: match.group(1) + '"' + new_id + '"', text)
        if new != text:
            if "export_presets.cfg" not in changes:
                changes.append("export_presets.cfg")
            if mode == "rewrite":
                with open(preset, "w", encoding="utf-8") as handle:
                    handle.write(new)

# Self-check after a rewrite: an allow-listed file that still holds the old
# identifier means the write did not take (unusual encoding, read-only file).
# In --check mode nothing was written, so there is nothing to verify.
leftover = []
if mode == "rewrite":
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for name in files:
            path = os.path.join(base, name)
            if not ALLOWED.search(os.path.relpath(path, root)):
                continue
            try:
                with open(path, encoding="utf-8") as handle:
                    text = handle.read()
            except (UnicodeDecodeError, OSError):
                continue
            for old in olds:
                if old and old in text:
                    leftover.append(os.path.relpath(path, root))
                    break

for rel in sorted(set(changes)):
    print("  " + ("would rewrite" if mode == "check" else "rewrote") + ": " + rel)

if leftover:
    print("  still contains the original identifier: " + ", ".join(sorted(set(leftover))))
    print("  The rewrite did not take in these files (unusual encoding or read-only file).")
    print("  Fix the file or add it to the allow-list in scripts/rewrite-bundle-id.sh.")
    sys.exit(1)

if mode == "check" and changes:
    print("  " + str(len(set(changes))) + " file(s) still need rewriting.")
    sys.exit(1)

print("  bundle identifier: " + new_id + (" (no file changes needed)" if not changes else ""))
PY

if [[ "${MODE}" == "check" ]]; then
  echo "Dry run passed: the tree already uses ${NEW_ID}."
else
  echo "Bundle identifier rewritten to ${NEW_ID}."
fi
