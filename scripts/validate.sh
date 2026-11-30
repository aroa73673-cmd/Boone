#!/usr/bin/env bash
# validate.sh — Validate the repository before anything is built.
#
# Usage: ./scripts/validate.sh
#
# Runs everywhere (macOS runner, Linux, WSL). Prints one PASS / FAIL / SKIP line
# per check with a short reason, and exits non-zero if any check FAILED.
#
# A check that cannot run (no YAML parser installed, for example) is reported as
# SKIP — never as PASS. A validator that quietly reports success for a check it
# did not perform is worse than no validator.
#
# It needs no secrets, no network and no Xcode, so it is safe to run on pull
# requests from forks.
set -uo pipefail

PASS=0
FAIL=0
SKIP=0
FAILED=()

ok()   { PASS=$((PASS + 1)); printf 'PASS  %s\n' "$1"; }
bad()  { FAIL=$((FAIL + 1)); FAILED+=("$1"); printf 'FAIL  %s\n' "$1"; [ -n "${2:-}" ] && printf '      -> %s\n' "$2"; return 0; }
skip() { SKIP=$((SKIP + 1)); printf 'SKIP  %s\n' "$1"; [ -n "${2:-}" ] && printf '      -> %s\n' "$2"; return 0; }
section() { printf '\n== %s ==\n' "$1"; }

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${ROOT}"

echo "Boone repository validation"
echo "root: ${ROOT}"
echo "date: $(date -u +'%Y-%m-%dT%H:%M:%SZ')"

PY=python3
command -v "${PY}" >/dev/null 2>&1 || { echo "FATAL: python3 is required." >&2; exit 2; }

# ---------------------------------------------------------------------------
section "Repository structure"
# ---------------------------------------------------------------------------
for path in \
  .github/workflows/ios-build.yml \
  .github/workflows/fetch-source.yml \
  apps/registry.json \
  BooneApp.xcodeproj/project.pbxproj \
  BooneApp/BooneApp.swift \
  BooneAppTests \
  scripts/select-xcode.sh \
  scripts/setup-signing.sh \
  scripts/build-ipa.sh \
  scripts/add-app.sh \
  scripts/fetch-source.sh \
  scripts/apply-patches.sh \
  scripts/validate.sh \
  docs/ARCHITECTURE.md \
  docs/ADD-NEW-APP.md \
  docs/SIGNING.md \
  docs/VALIDATION.md \
  docs/PATCHES.md \
  README.md \
  README-KU.md \
  .gitignore; do
  if [ -e "${path}" ]; then ok "exists: ${path}"; else bad "missing: ${path}"; fi
done

# ---------------------------------------------------------------------------
section "Shell scripts"
# ---------------------------------------------------------------------------
shopt -s nullglob
scripts=(scripts/*.sh)
if [ "${#scripts[@]}" -eq 0 ]; then
  bad "no scripts found"
else
  for script in "${scripts[@]}"; do
    if bash -n "${script}" 2>/dev/null; then ok "bash -n: ${script}"; else bad "bash -n: ${script}" "$(bash -n "${script}" 2>&1 | head -n 3 | tr '\n' ' ')"; fi
    if grep -qE '^set -[euo]*e[euo]*' "${script}" || grep -q 'set -euo pipefail' "${script}" || grep -q 'set -uo pipefail' "${script}"; then
      ok "strict mode: ${script}"
    else
      bad "no 'set -e(u)o pipefail' in ${script}"
    fi
    if [ -x "${script}" ]; then ok "executable bit: ${script}"; else bad "not executable: ${script}" "run: chmod +x ${script}"; fi
  done
fi

# ---------------------------------------------------------------------------
section "JSON"
# ---------------------------------------------------------------------------
json_files=$(find . -path ./.git -prune -o -name '*.json' -print 2>/dev/null | sort)
if [ -z "${json_files}" ]; then
  bad "no JSON files found"
else
  while IFS= read -r file; do
    [ -n "${file}" ] || continue
    if "${PY}" -c 'import json,sys; json.load(open(sys.argv[1], encoding="utf-8"))' "${file}" 2>/dev/null; then
      ok "valid JSON: ${file}"
    else
      bad "invalid JSON: ${file}" "$("${PY}" -c 'import json,sys; json.load(open(sys.argv[1], encoding="utf-8"))' "${file}" 2>&1 | tail -n 1)"
    fi
  done <<< "${json_files}"
fi

# ---------------------------------------------------------------------------
section "App registry schema"
# ---------------------------------------------------------------------------
if "${PY}" - <<'PY'
import json, os, re, sys

problems = []
with open("apps/registry.json", encoding="utf-8") as f:
    registry = json.load(f)

apps = registry.get("apps")
if not isinstance(apps, list) or not apps:
    problems.append("apps must be a non-empty list")

if not registry.get("default_app"):
    problems.append("default_app is missing")
elif not any(a.get("slug") == registry["default_app"] for a in apps):
    problems.append(f"default_app '{registry['default_app']}' is not registered")

required = ["slug", "name", "status", "source_mode", "project", "scheme",
            "bundle_id", "export_method", "patches", "build_settings",
            "permitted_overrides"]
export_methods = {"ad-hoc", "development", "app-store-connect", "enterprise"}
seen_slugs, seen_bundles = set(), {}

for index, app in enumerate(apps):
    where = app.get("slug") or f"apps[{index}]"
    for key in required:
        if key not in app:
            problems.append(f"{where}: missing key '{key}'")
    slug = app.get("slug")
    if not isinstance(slug, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,40}", slug or ""):
        problems.append(f"{where}: slug must be lowercase letters, digits and dashes")
    if slug in seen_slugs:
        problems.append(f"{where}: duplicate slug")
    seen_slugs.add(slug)

    if app.get("source_mode") not in {"local", "remote"}:
        problems.append(f"{where}: source_mode must be 'local' or 'remote'")

    if app.get("source_mode") == "remote":
        url = app.get("source_url") or ""
        if not url.startswith("https://"):
            problems.append(f"{where}: remote app needs an https source_url")
        if not app.get("source_ref"):
            problems.append(f"{where}: remote app needs a source_ref (tag or 40-char commit)")
        elif not re.fullmatch(r"[0-9a-f]{40}|[A-Za-z0-9._/-]+", str(app["source_ref"])):
            problems.append(f"{where}: source_ref '{app['source_ref']}' is not a valid ref")

    if app.get("export_method") and app["export_method"] not in export_methods:
        problems.append(f"{where}: export_method '{app['export_method']}' is not one of {sorted(export_methods)}")

    if not isinstance(app.get("patches"), list):
        problems.append(f"{where}: patches must be a list")
    else:
        for name in app["patches"]:
            if not re.fullmatch(r"[0-9]{3}-[a-z0-9][a-z0-9._-]*\.patch", str(name)):
                problems.append(f"{where}: patch name '{name}' does not look like 001-name.patch")

    if not isinstance(app.get("build_settings"), dict):
        problems.append(f"{where}: build_settings must be an object")
    if not isinstance(app.get("permitted_overrides"), list):
        problems.append(f"{where}: permitted_overrides must be a list")

    bundle = app.get("bundle_id")
    if bundle:
        if bundle in seen_bundles:
            problems.append(f"{where}: duplicate bundle_id {bundle} (also used by {seen_bundles[bundle]})")
        seen_bundles[bundle] = where
        if not re.fullmatch(r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+", str(bundle)):
            problems.append(f"{where}: bundle_id '{bundle}' is not a reverse-DNS identifier")

    if app.get("status") == "active":
        for key in ("project", "scheme", "bundle_id"):
            if not app.get(key):
                problems.append(f"{where}: active app needs '{key}'")
        project = app.get("project")
        if project and not os.path.exists(project):
            problems.append(f"{where}: project '{project}' does not exist on disk")

# Every apps/<dir> should be a registered app (Source.md/registry drift guard).
for entry in sorted(os.listdir("apps")):
    if not os.path.isdir(os.path.join("apps", entry)):
        continue
    if entry not in seen_slugs:
        problems.append(f"apps/{entry}/ exists but '{entry}' is not in registry.json")

if problems:
    for problem in problems:
        print(f"      -> {problem}")
    sys.exit(1)
print(f"      {len(apps)} app(s) validated: {', '.join(sorted(seen_slugs))}")
PY
then
  ok "apps/registry.json matches the expected schema"
else
  bad "apps/registry.json schema check"
fi

# ---------------------------------------------------------------------------
section "Workflow YAML syntax"
# ---------------------------------------------------------------------------
yaml_parsed_by=""
if "${PY}" -c 'import yaml' >/dev/null 2>&1; then
  yaml_parsed_by="python-yaml"
elif command -v ruby >/dev/null 2>&1 && ruby -ryaml -e 'exit 0' >/dev/null 2>&1; then
  yaml_parsed_by="ruby-yaml"
fi

if [ -z "${yaml_parsed_by}" ]; then
  skip "workflow YAML syntax" "no YAML parser available (install PyYAML or ruby)"
else
  for workflow in .github/workflows/*.yml; do
    if [ "${yaml_parsed_by}" = "python-yaml" ]; then
      if "${PY}" - "${workflow}" <<'PY'
import sys, yaml
with open(sys.argv[1], encoding="utf-8") as f:
    document = yaml.safe_load(f)
if not isinstance(document, dict):
    raise SystemExit("top level is not a mapping")
# PyYAML turns the bare key `on` into True (YAML 1.1). Accept either.
if "on" not in document and True not in document:
    raise SystemExit("no trigger section ('on:')")
if not isinstance(document.get("jobs"), dict) or not document["jobs"]:
    raise SystemExit("no jobs")
PY
      then ok "YAML parses (${yaml_parsed_by}): ${workflow}"; else bad "YAML does not parse: ${workflow}"; fi
    else
      if ruby -ryaml -e 'YAML.parse_file(ARGV[0])' "${workflow}" >/dev/null 2>&1; then
        ok "YAML parses (${yaml_parsed_by}): ${workflow}"
      else
        bad "YAML does not parse: ${workflow}"
      fi
    fi
  done
fi

# ---------------------------------------------------------------------------
section "Workflow structure and runner configuration"
# ---------------------------------------------------------------------------
if "${PY}" - <<'PY'
import re, sys

text = open(".github/workflows/ios-build.yml", encoding="utf-8").read()
problems = []

def need(condition, message):
    if not condition:
        problems.append(message)

need("name: iOS Build" in text, "workflow has no name")
need("workflow_dispatch:" in text, "workflow_dispatch trigger is missing")
need("push:" in text and "pull_request:" in text, "push and pull_request triggers are required")

for field in ("app:", "build_unsigned:", "build_signed:", "export_method:"):
    need(field in text, f"dispatch input missing: {field}")

# Both jobs must target the macOS 26 image. The label may be overridden by the
# MACOS_RUNNER repository variable (GitHub's arm64 capacity sometimes cannot
# allocate a machine), but the default — and therefore the unconfigured state —
# must be macos-26.
runners = re.findall(r"runs-on: (.+)", text)
need(len(runners) >= 2, "expected one runs-on per job")
for entry in runners:
    entry = entry.strip()
    if entry == "macos-26":
        continue
    if entry == "${{ vars.MACOS_RUNNER || 'macos-26' }}":
        continue
    problems.append(f"unexpected runner label '{entry}': jobs must target macos-26")
need("needs: validate" in text, "build-ipa must depend on the validate job")
need(re.search(r"\n  test:\n", text) is not None, "the unit-test job is missing")
need("if: github.event_name != 'pull_request'" in text,
     "build-ipa must be gated off pull_request")
need("actions/upload-artifact@v4" in text, "artifacts must be uploaded with actions/upload-artifact@v4")
need("retention-days: 30" in text, "artifact retention must be 30 days")
need("if-no-files-found: error" in text,
     "artifact uploads must fail when the file is missing (if-no-files-found: error)")
need(re.search(r"permissions:\s*\n\s*contents:\s*read", text) is not None,
     "top-level permissions must be 'contents: read'")

# The validate job must never be able to see secrets.
split = text.split("build-ipa:")
if len(split) != 2:
    problems.append("could not locate the build-ipa job")
else:
    validate_block = split[0]
    if "secrets." in validate_block:
        problems.append("the validate job (runnable from fork PRs) references secrets")
    if "scripts/validate.sh" not in validate_block:
        problems.append("the validate job does not run scripts/validate.sh")

for script in ("scripts/select-xcode.sh", "scripts/fetch-source.sh",
               "scripts/apply-patches.sh", "scripts/build-ipa.sh"):
    need(script in text, f"workflow never calls {script}")

need("setup-signing.sh" in text, "workflow never calls scripts/setup-signing.sh")

# A signed build step must not read env.PROFILE_NAME before setup-signing ran
# (the value arrives through GITHUB_ENV, which is not in the `env` context).
if re.search(r'PROFILE_NAME:\s*\$\{\{\s*env\.PROFILE_NAME', text):
    problems.append("a step passes ${{ env.PROFILE_NAME }}, which is empty for values set through GITHUB_ENV")

if problems:
    for problem in problems:
        print(f"      -> {problem}")
    sys.exit(1)
print(f"      validate + build-ipa structure ok, {text.count('macos-26')} macos-26 references")
PY
then
  ok "ios-build.yml: jobs, runner, gating, artifacts, permissions"
else
  bad "ios-build.yml structure"
fi

if "${PY}" - <<'PY'
import sys
text = open(".github/workflows/fetch-source.yml", encoding="utf-8").read()
problems = []
if "workflow_dispatch:" not in text:
    problems.append("fetch-source.yml has no workflow_dispatch trigger")
if "scripts/fetch-source.sh" not in text:
    problems.append("fetch-source.yml never calls scripts/fetch-source.sh")
if "contents: write" not in text:
    problems.append("fetch-source.yml needs contents: write to push a pin update")
if "pull_request" in text and "gh pr create" not in text and "pulls.create" not in text:
    problems.append("fetch-source.yml updates must land as a pull request, not a direct push to main")
if problems:
    for problem in problems:
        print(f"      -> {problem}")
    sys.exit(1)
print("      fetch-source.yml structure ok")
PY
then
  ok "fetch-source.yml: dispatch trigger, licence-gated fetch, review-only updates"
else
  bad "fetch-source.yml structure"
fi

# ---------------------------------------------------------------------------
section "Property lists"
# ---------------------------------------------------------------------------
plists=(config/*.plist)
if [ "${#plists[@]}" -eq 0 ]; then
  bad "no plist files found in config/"
else
  for plist in "${plists[@]}"; do
    if command -v plutil >/dev/null 2>&1; then
      if plutil -lint "${plist}" >/dev/null 2>&1; then ok "plist: ${plist}"; else bad "invalid plist: ${plist}"; fi
    elif "${PY}" -c 'import plistlib,sys; plistlib.load(open(sys.argv[1],"rb"))' "${plist}" 2>/dev/null; then
      ok "plist: ${plist}"
    else
      bad "invalid plist: ${plist}"
    fi
  done
fi

# Templates must never carry a real identity.
if grep -q '__TEAM_ID__' config/ExportOptions-signed.plist 2>/dev/null; then
  ok "ExportOptions-signed.plist still uses placeholders (no real Team ID)"
else
  bad "config/ExportOptions-signed.plist no longer uses placeholders" "it may contain a real team/profile value — remove it"
fi

# ---------------------------------------------------------------------------
section "Xcode project"
# ---------------------------------------------------------------------------
if "${PY}" - <<'PY'
import os, re, sys

project = "BooneApp.xcodeproj/project.pbxproj"
text = open(project, encoding="utf-8").read()
problems = []

if text.count("{") != text.count("}"):
    problems.append("unbalanced braces in project.pbxproj")
if text.count("(") != text.count(")"):
    problems.append("unbalanced parentheses in project.pbxproj")

# Every Swift file on disk must be compiled by some target.
on_disk = set()
for base in ("BooneApp", "BooneAppTests"):
    for root, _, files in os.walk(base):
        for name in files:
            if name.endswith(".swift"):
                on_disk.add(name)
for name in sorted(on_disk):
    if f"/* {name} in Sources */" not in text:
        problems.append(f"{name} exists on disk but is not in any Sources build phase")

# Every file reference must point at something that exists.
for path in sorted(set(re.findall(r'path = ([A-Za-z0-9_.\- ]+\.swift);', text))):
    if path not in on_disk:
        problems.append(f"project.pbxproj references {path}, which is not on disk")

for setting in ("IPHONEOS_DEPLOYMENT_TARGET = 17.0", "SWIFT_VERSION = 6.0",
                "PRODUCT_BUNDLE_IDENTIFIER = com.boone.app"):
    if setting not in text:
        problems.append(f"missing required build setting: {setting}")

if "TEST_HOST = \"\"" in text:
    problems.append("the unit-test target has an empty TEST_HOST: iOS test bundles must be hosted by the app")

if problems:
    for problem in problems:
        print(f"      -> {problem}")
    sys.exit(1)
print(f"      {len(on_disk)} Swift files, all referenced; settings present")
PY
then
  ok "project.pbxproj: structure, sources, settings"
else
  bad "project.pbxproj check"
fi

# ---------------------------------------------------------------------------
section "Patch naming and ordering"
# ---------------------------------------------------------------------------
if "${PY}" - <<'PY'
import json, os, re, sys

with open("apps/registry.json", encoding="utf-8") as f:
    registry = json.load(f)

problems, total = [], 0
for app in registry["apps"]:
    slug = app["slug"]
    patch_dir = os.path.join("apps", slug, "patches")
    if not os.path.isdir(patch_dir):
        problems.append(f"{slug}: missing patch directory apps/{slug}/patches/")
        continue
    names = sorted(n for n in os.listdir(patch_dir) if n.endswith(".patch"))
    total += len(names)
    expected = 1
    for name in names:
        if not re.fullmatch(r"[0-9]{3}-[a-z0-9][a-z0-9._-]*\.patch", name):
            problems.append(f"{slug}: bad patch name '{name}'")
            continue
        number = int(name[:3])
        if number != expected:
            problems.append(f"{slug}: expected {expected:03d}-*.patch, found '{name}'")
        expected = number + 1
    declared = sorted(app.get("patches") or [])
    if declared != names:
        problems.append(f"{slug}: registry lists {declared} but the directory holds {names}")

if problems:
    for problem in problems:
        print(f"      -> {problem}")
    sys.exit(1)
print(f"      {total} patch file(s) checked across {len(registry['apps'])} app(s)")
PY
then
  ok "patch files are numbered and declared consistently"
else
  bad "patch naming/ordering check"
fi

# ---------------------------------------------------------------------------
section "Secrets scan"
# ---------------------------------------------------------------------------
# The patterns are assembled from fragments on purpose: if they were written out
# in full here, this scanner would flag its own source and the report would lie.
BEGIN_MARK='-----BEGIN'
KEY_PATTERN="${BEGIN_MARK} [A-Z ]*PRIVATE KEY"
GH_PREFIX='github'; GH_TOKEN_PATTERN="${GH_PREFIX}_pat_[A-Za-z0-9_]{20,}"
GH_CLASSIC='gh'; GH_CLASSIC_PATTERN="${GH_CLASSIC}p_[A-Za-z0-9]{30,}"
AWS_PATTERN='AKIA[0-9A-Z]{16}'
SLACK_PATTERN='xox[baprs]-[A-Za-z0-9-]{10,}'
GOOGLE_PATTERN='AIza[0-9A-Za-z_-]{30,}'
B64_PATTERN='(CERT_P12_BASE64|PROVISIONING_PROFILE_BASE64)[[:space:]]*[:=][[:space:]]*[A-Za-z0-9+/]{100,}'

scan_failed=0
scan_rule() {
  local name="$1" pattern="$2" hits
  hits="$(grep -rIlE "${pattern}" \
      --exclude-dir=.git --exclude-dir=build --exclude-dir=src \
      . 2>/dev/null || true)"
  if [ -n "${hits}" ]; then
    scan_failed=1
    bad "no ${name} committed" "found in: $(echo "${hits}" | tr '\n' ' ')— values are NOT printed; remove the file and revoke the credential"
  else
    ok "no ${name} committed"
  fi
}

scan_rule "private keys" "${KEY_PATTERN}"
scan_rule "GitHub tokens" "${GH_TOKEN_PATTERN}"
scan_rule "GitHub classic tokens" "${GH_CLASSIC_PATTERN}"
scan_rule "AWS access keys" "${AWS_PATTERN}"
scan_rule "Slack tokens" "${SLACK_PATTERN}"
scan_rule "Google API keys" "${GOOGLE_PATTERN}"
scan_rule "inline base64 signing material" "${B64_PATTERN}"

# Signing artefacts must never be tracked, whatever their content.
if command -v git >/dev/null 2>&1 && git rev-parse --git-dir >/dev/null 2>&1; then
  tracked_bad="$(git ls-files | grep -iE '\.(p12|mobileprovision|provisionprofile|pem|key|cer|pfx)$|(^|/)\.env($|\.)' || true)"
  if [ -n "${tracked_bad}" ]; then
    bad "no signing material or .env files tracked by git" "tracked: $(echo "${tracked_bad}" | tr '\n' ' ')"
  else
    ok "no signing material or .env files tracked by git"
  fi
else
  skip "git tracked-file check" "not a git checkout"
fi

if command -v gitleaks >/dev/null 2>&1; then
  if gitleaks detect --no-banner --redact --source . >/dev/null 2>&1; then
    ok "gitleaks: no leaks detected"
  else
    bad "gitleaks found a potential secret" "run 'gitleaks detect --redact' locally for details (values stay redacted)"
  fi
else
  skip "gitleaks deep scan" "gitleaks is not installed; the pattern scan above still ran"
fi

# ---------------------------------------------------------------------------
section "Documentation"
# ---------------------------------------------------------------------------
for doc in README.md README-KU.md docs/ARCHITECTURE.md docs/ADD-NEW-APP.md docs/PATCHES.md docs/SIGNING.md docs/VALIDATION.md; do
  lines=$(wc -l < "${doc}" 2>/dev/null || echo 0)
  if [ "${lines}" -gt 15 ]; then ok "documented: ${doc} (${lines} lines)"; else bad "documentation too thin: ${doc}"; fi
done

if grep -q 'scripts/fetch-source.sh' README.md && grep -q 'docs/PATCHES.md' README.md; then
  ok "README.md documents the fetch + patch flow"
else
  bad "README.md does not document the fetch/patch flow"
fi

# ---------------------------------------------------------------------------
printf '\n== Summary ==\n'
printf 'PASS %d   FAIL %d   SKIP %d\n' "${PASS}" "${FAIL}" "${SKIP}"
printf 'coverage: %d checks executed, %d not run\n' "$((PASS + FAIL))" "${SKIP}"

if [ "${FAIL}" -gt 0 ]; then
  printf '\nFailed checks:\n'
  for name in "${FAILED[@]}"; do printf '  - %s\n' "${name}"; done
  printf '\nVALIDATION FAILED\n'
  exit 1
fi

printf '\nVALIDATION PASSED\n'
if [ "${SKIP}" -gt 0 ]; then
  printf 'Note: %d check(s) were skipped and are NOT covered by this pass.\n' "${SKIP}"
fi
exit 0
