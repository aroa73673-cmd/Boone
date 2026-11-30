#!/usr/bin/env bash
# setup-signing.sh — Install signing material from environment variables.
#
# Required environment variables (set from GitHub Secrets in the workflow;
# NEVER put real values in a file, in chat, or in the repository):
#   CERT_P12_BASE64               base64 of the .p12 (certificate + private key)
#   CERT_PASSWORD                 password of the .p12
#   PROVISIONING_PROFILE_BASE64   base64 of the .mobileprovision file
#   PROFILE_NAME                  (optional) profile name; if unset, it is
#                                 read from the profile itself
#
# Behaviour:
#   * Fails immediately, with a named error, if any required value is
#     missing or empty. GitHub resolves a missing secret to an empty
#     string, so this check must happen BEFORE any base64 decode —
#     otherwise a zero-byte file fails several steps later, cryptically.
#   * Creates a temporary keychain under $RUNNER_TEMP (or a mktemp dir)
#     with a random password, imports the .p12 with
#     `security import -T /usr/bin/codesign`, and sets the key partition
#     list so codesign can use it without an interactive prompt.
#   * Installs the profile into ~/Library/MobileDevice/Provisioning Profiles.
#   * Prints the paths it created (KEYCHAIN_PATH, PROFILE_PATH,
#     PROFILE_NAME) for the caller. It NEVER prints a secret.
#   * Deletes every decoded file on exit (trap), success or failure.
#     On a GitHub runner the whole machine is destroyed after the job
#     anyway; this is defence in depth.
#
# This script only runs on macOS.
set -euo pipefail

fail() { echo "ERROR (setup-signing): $*" >&2; exit 1; }

[[ "$(uname -s)" == "Darwin" ]] || fail "macOS only (this machine is $(uname -s))."

# --- 1. Validate inputs before decoding anything ---------------------------
: "${CERT_P12_BASE64:?CERT_P12_BASE64 is not set or empty. Set it as a GitHub Secret (base64 of your .p12).}"
: "${CERT_PASSWORD:?CERT_PASSWORD is not set or empty. Set it as a GitHub Secret.}"
: "${PROVISIONING_PROFILE_BASE64:?PROVISIONING_PROFILE_BASE64 is not set or empty. Set it as a GitHub Secret (base64 of your .mobileprovision).}"

WORKDIR="${RUNNER_TEMP:-$(mktemp -d)}"
mkdir -p "${WORKDIR}"
CERT_PATH="${WORKDIR}/certificate.p12"
PROFILE_PATH="${WORKDIR}/profile.mobileprovision"

cleanup() {
  rm -f "${CERT_PATH}" "${PROFILE_PATH}" "${PROFILE_PLIST:-}" 2>/dev/null || true
}
trap cleanup EXIT

# --- 2. Decode, and verify the decoded files are not empty -----------------
printf '%s' "${CERT_P12_BASE64}" | base64 --decode > "${CERT_PATH}"
printf '%s' "${PROVISIONING_PROFILE_BASE64}" | base64 --decode > "${PROFILE_PATH}"
[[ -s "${CERT_PATH}" ]] || fail "Decoded certificate is empty — CERT_P12_BASE64 is probably wrong or truncated."
[[ -s "${PROFILE_PATH}" ]] || fail "Decoded provisioning profile is empty — PROVISIONING_PROFILE_BASE64 is probably wrong or truncated."

# --- 3. Resolve the profile name -------------------------------------------
# The profile is a CMS-signed plist; security cms -D decodes it to a
# plain plist file, which PlistBuddy can then read reliably.
PROFILE_PLIST="${WORKDIR}/profile.plist"
security cms -D -i "${PROFILE_PATH}" > "${PROFILE_PLIST}" 2>/dev/null \
  || fail "Could not decode the provisioning profile (security cms -D failed). The profile file may be corrupt."
[[ -s "${PROFILE_PLIST}" ]] || fail "Decoded provisioning profile is empty."

if [[ -z "${PROFILE_NAME:-}" ]]; then
  PROFILE_NAME="$(/usr/libexec/PlistBuddy -c 'Print :Name' "${PROFILE_PLIST}" 2>/dev/null || true)"
  [[ -n "${PROFILE_NAME}" ]] || fail "Could not read the profile name from the provisioning profile."
  echo "Profile name read from profile: ${PROFILE_NAME}"
fi

# --- 4. Temporary keychain --------------------------------------------------
KEYCHAIN_PATH="${WORKDIR}/build.keychain-db"
KEYCHAIN_PASSWORD="$(openssl rand -base64 32)"
security create-keychain -p "${KEYCHAIN_PASSWORD}" "${KEYCHAIN_PATH}"
security set-keychain-settings -lut 21600 "${KEYCHAIN_PATH}"
security unlock-keychain -p "${KEYCHAIN_PASSWORD}" "${KEYCHAIN_PATH}"
security import "${CERT_PATH}" \
  -P "${CERT_PASSWORD}" \
  -A -t cert -f pkcs12 -k "${KEYCHAIN_PATH}"
security set-key-partition-list -S apple-tool:,apple:,codesign: -s -k "${KEYCHAIN_PASSWORD}" "${KEYCHAIN_PATH}"
security list-keychain -d user -s "${KEYCHAIN_PATH}"

# Verify the identity actually landed in the keychain.
if ! security find-identity -v -p codesigning "${KEYCHAIN_PATH}" | grep -q " 1) "; then
  fail "No codesigning identity found in the keychain after importing the .p12. The certificate may be expired, or the .p12 may not contain its private key."
fi

# --- 5. Install the provisioning profile ------------------------------------
PROFILE_DIR="${HOME}/Library/MobileDevice/Provisioning Profiles"
mkdir -p "${PROFILE_DIR}"
PROFILE_UUID="$(/usr/libexec/PlistBuddy -c 'Print :UUID' "${PROFILE_PLIST}" 2>/dev/null || true)"
[[ -n "${PROFILE_UUID}" ]] || fail "Could not read the UUID from the provisioning profile."
cp "${PROFILE_PATH}" "${PROFILE_DIR}/${PROFILE_UUID}.mobileprovision"

# --- 6. Report (paths only — never secrets) ---------------------------------
echo "Signing material installed."
echo "KEYCHAIN_PATH=${KEYCHAIN_PATH}"
echo "PROFILE_PATH=${PROFILE_DIR}/${PROFILE_UUID}.mobileprovision"
echo "PROFILE_NAME=${PROFILE_NAME}"
echo "PROFILE_UUID=${PROFILE_UUID}"

# Export for the calling step (GitHub Actions) when available.
if [[ -n "${GITHUB_ENV:-}" ]]; then
  {
    echo "KEYCHAIN_PATH=${KEYCHAIN_PATH}"
    echo "PROFILE_NAME=${PROFILE_NAME}"
  } >> "${GITHUB_ENV}"
fi
