#!/usr/bin/env bash
# lanes/unity.sh — EXPERIMENTAL Unity iOS lane, gated by secrets and disk.
#
# Usage:
#   ./scripts/lanes/unity.sh --app SLUG [--check]
#
#   --check   Measure this machine and refuse if the lane cannot work: needs
#             Unity credentials, the pinned editor version, >= 25 GB free and
#             a fetched Unity project. Writes nothing, installs nothing.
#
# Unity is NOT production-ready here. Installing the editor (~10 GB), its iOS
# module (~5 GB) and importing a project on a 14 GB runner is the experiment
# docs/ENGINES.md describes; it may simply not fit. Until a real build is green,
# the registry marks any active Unity app as unverified and preflight warns.
set -euo pipefail

fail() { echo "ERROR (unity-lane): $*" >&2; exit 1; }
note() { echo "  $*"; }

MIN_FREE_GB="${UNITY_MIN_FREE_GB:-25}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "${ROOT}"

SLUG=""
REGISTRY="${REGISTRY:-apps/registry.json}"
CHECK_ONLY=0
while [[ $# -gt 0 ]]; do
  case "$1" in
    --app)   [[ $# -ge 2 ]] || fail "--app needs a value"; SLUG="$2"; shift 2 ;;
    --registry) [[ $# -ge 2 ]] || fail "--registry needs a value"; REGISTRY="$2"; shift 2 ;;
    --check) CHECK_ONLY=1; shift ;;
    -h|--help) sed -n '2,14p' "${BASH_SOURCE[0]}"; exit 0 ;;
    *)       fail "unknown argument: $1 (run --help)" ;;
  esac
done

command -v python3 >/dev/null 2>&1 || fail "python3 is required."

if [[ -z "${SLUG}" ]]; then
  SLUG="$(python3 - "${REGISTRY}" <<'PY'
import json, sys
with open(sys.argv[1], encoding="utf-8") as handle:
    print(json.load(handle).get("default_app", ""))
PY
)"
fi

IFS='|' read -r BUILD_TYPE ENGINE < <(python3 - "${REGISTRY}" "${SLUG}" <<'PY'
import sys
sys.path.insert(0, "scripts")
import registry_lib

registry = registry_lib.load(sys.argv[1])
app = registry_lib.find(registry, sys.argv[2])
if app is None:
    print("MISSING|")
    raise SystemExit(0)
view = registry_lib.normalise(app)
print("|".join([view["build_type"], view["engine_version"]]))
PY
)
[[ "${BUILD_TYPE}" != "MISSING" ]] || fail "app '${SLUG}' is not registered."
[[ "${BUILD_TYPE}" == "unity" ]] || fail "app '${SLUG}' is build_type '${BUILD_TYPE}', not 'unity'."
[[ -n "${ENGINE}" ]] || fail "no engine_version for '${SLUG}' (e.g. 2022.3.62f1)."

free_gb() { df -k . | awk 'NR==2{printf "%d", $4/1024/1024}'; }

echo "=== unity lane (experimental): ${SLUG} (Unity ${ENGINE}) ==="
echo "Free disk: $(free_gb) GB (need ${MIN_FREE_GB} GB)"

reasons=()
[[ -n "${UNITY_LICENSE:-}" ]] || reasons+=("UNITY_LICENSE is not set")
[[ -n "${UNITY_EMAIL:-}" ]] || reasons+=("UNITY_EMAIL is not set")
[[ -n "${UNITY_PASSWORD:-}" ]] || reasons+=("UNITY_PASSWORD is not set")
[[ "$(free_gb)" -ge "${MIN_FREE_GB}" ]] || reasons+=("only $(free_gb) GB free, need ${MIN_FREE_GB} GB")
[[ -d "apps/${SLUG}/src/Assets" ]] || reasons+=("no fetched Unity project at apps/${SLUG}/src")

if [[ "${#reasons[@]}" -gt 0 ]]; then
  for reason in "${reasons[@]}"; do
    note "not ready: ${reason}"
  done
  if [[ "${CHECK_ONLY}" -eq 1 ]]; then
    echo "UNITY LANE NOT READY (${#reasons[@]} reason(s))"
    exit 1
  fi
  fail "the Unity lane cannot run here: ${reasons[*]}. See docs/ENGINES.md#unity. This lane is experimental and must not be reported as working."
fi

if [[ "${CHECK_ONLY}" -eq 1 ]]; then
  echo "UNITY LANE READY (gates passed; the editor install itself is still unproven)"
  exit 0
fi

[[ "$(uname -s)" == "Darwin" ]] || fail "macOS only (this machine is $(uname -s))."

# Real activation needs the Unity licensing tools, which this repository does
# not vendor. The honest step is to say so rather than to pretend.
LICENSING_TOOL="build/tools/unity/Unity.Licensing.Client"
if [[ ! -x "${LICENSING_TOOL}" ]]; then
  fail "Unity activation tooling is missing. Unity cannot be activated from a personal licence non-interactively without the licensing client; download it from Unity, place it at ${LICENSING_TOOL}, and re-run. Unity remains experimental (docs/ENGINES.md#unity)."
fi

note "the editor install, activation and Xcode export are not implemented past this point"
fail "Unity builds are not supported yet. Use build_type 'unity' only for experimentation; a real build must be proven before this lane may claim success (docs/ENGINES.md#unity)."
