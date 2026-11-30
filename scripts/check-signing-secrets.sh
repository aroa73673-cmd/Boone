#!/usr/bin/env bash
# check-signing-secrets.sh — are the signing secrets present? Names only.
#
# Usage:
#   ./scripts/check-signing-secrets.sh [--secret-set NAME] [--required]
#
#   --secret-set NAME  Look for NAME_* secrets first (e.g. "beta" ->
#                      BETA_IOS_P12_BASE64), then fall back to the repository-
#                      wide names. Default: the registry's signing.secret_set.
#   --required         Exit 1 when material is missing (a signed build was
#                      requested). Without it, missing material is a notice and
#                      the exit status is 0, so unsigned builds keep working.
#
# Always writes available=true|false to $GITHUB_OUTPUT. Never prints a value:
# only names, and only the names that are missing.
#
# A limitation worth stating plainly: GitHub Actions cannot look up a secret by
# a computed name, so the workflow can only pass the repository-wide secrets
# (D7). The prefixed form is for environments/forks that do inject app-specific
# names; the fallback keeps the current setup working.
set -euo pipefail

SECRET_SET=""
REQUIRED=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --secret-set) [[ $# -ge 2 ]] || { echo "ERROR (signing): --secret-set needs a value" >&2; exit 2; }; SECRET_SET="$2"; shift 2 ;;
    --required)   REQUIRED=1; shift ;;
    -h|--help)    sed -n '2,20p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *)            echo "ERROR (signing): unknown argument: $1" >&2; exit 2 ;;
  esac
done

PREFIX=""
if [[ -n "${SECRET_SET}" && "${SECRET_SET}" != "default" ]]; then
  PREFIX="$(printf '%s' "${SECRET_SET}" | tr '[:lower:]' '[:upper:]')_"
fi

# base name -> repository-wide fallback
BASES=(IOS_P12_BASE64 IOS_P12_PASSWORD IOS_MOBILEPROVISION_BASE64 IOS_TEAM_ID)
FALLBACKS=(CERT_P12_BASE64 CERT_PASSWORD PROVISIONING_PROFILE_BASE64 TEAM_ID)

missing=()
present=()
for index in "${!BASES[@]}"; do
  base="${BASES[$index]}"
  fallback="${FALLBACKS[$index]}"
  prefixed="${PREFIX}${base}"
  if [[ -n "${!prefixed:-}" ]]; then
    present+=("${prefixed}")
  elif [[ -n "${!fallback:-}" ]]; then
    present+=("${fallback}")
  else
    if [[ -n "${PREFIX}" ]]; then
      missing+=("${prefixed} (or ${fallback})")
    else
      missing+=("${fallback}")
    fi
  fi
done

if [[ "${#missing[@]}" -eq 0 ]]; then
  echo "Signing material present: ${present[*]}"
  if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
    echo "available=true" >> "${GITHUB_OUTPUT}"
  fi
  exit 0
fi

echo "Signing material missing: ${missing[*]}"
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  echo "available=false" >> "${GITHUB_OUTPUT}"
fi

if [[ "${REQUIRED}" -eq 1 ]]; then
  echo "ERROR (signing): a signed build was requested but these secrets are not set: ${missing[*]}. Add them in Settings > Secrets and variables > Actions (docs/SIGNING.md), or run with build_signed=false." >&2
  exit 1
fi

if [[ -n "${GITHUB_ACTIONS:-}" ]]; then
  echo "::notice::Signing secrets missing (${missing[*]}); an unsigned IPA can still be built."
fi
exit 0
