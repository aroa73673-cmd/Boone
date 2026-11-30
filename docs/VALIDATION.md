# Validation report — Boone foundation

Date: 2026-11-30. Validated on this Linux VM. The validator is
`/tmp/validate_boone.py` (kept outside the repo so the repo stays
clean; re-run it after any change by copying it back, or ask the
maintainer to add it under `scripts/` if it should live in the repo).

## What was validated here (all passed)

- **Workflow YAML** parses (PyYAML 6.0.1); jobs are exactly
  `validate` + `build-ipa`; both run on `macos-26`; the `build-ipa`
  job is gated off `pull_request`; triggers are push /
  pull_request / workflow_dispatch.
- **Plists** (`config/ExportOptions-*.plist`) are valid XML plists
  (plistlib); the signed template contains only `__PLACEHOLDER__`
  values.
- **Asset catalog JSON** (3 files) and **`apps/registry.json`**
  parse; the registry contains the `boone` app.
- **`project.pbxproj`**: balanced braces/parens; 60 objects, every
  referenced UUID defined; all 14 referenced Swift files exist on
  disk; all 14 Swift files on disk are referenced; required settings
  present (iOS 17.0 deployment target, Swift 6.0, bundle ID
  `com.boone.app`, marketing version 1.0.0, app + unit-test targets,
  `PBXContainerItemProxy` for the test dependency).
- **Shell scripts**: `bash -n` clean for all four; all contain
  `set -euo pipefail`; all are executable. `select-xcode.sh`,
  `build-ipa.sh` and `setup-signing.sh` were run on Linux and
  correctly exit 1 with a clear "macOS only" error instead of
  pretending to work.
- **Swift**: 14 files, balanced braces/parens, `@main` exactly once,
  no TODO/FIXME placeholders.
- **No-secrets scan**: 0 hits (private keys, Amp provider tokens,
  GitHub tokens, AWS keys, certificates, password assignments).
- **Workflow/script cross-checks**: workflow references all three
  build scripts and both signing secrets; `build-ipa.sh` invokes
  `-exportArchive` exactly once (signed path only) and builds the
  unsigned IPA via a Payload zip.
- **`add-app.sh` (functional test, throwaway copy)**: scaffolds
  `apps/testapp/` + `build.json`, registers the app with
  `project: null, scheme: null, status: scaffolded`, and a second
  run for the same slug fails cleanly with exit 1. Temp copy removed.
- **Registry resolution**: the workflow's resolve logic returns
  `BooneApp.xcodeproj` / `BooneApp` for slug `boone`, and correctly
  reports a missing app for an unknown slug.

## What was NOT validated here (cannot be, on Linux)

- **The Mac build itself.** `xcodebuild`, `xcode-select`, `security`,
  `codesign` and Swift do not exist on this Linux VM (checked:
  `which swift xcodebuild shellcheck yamllint` — none present).
  No Mac build, simulator build, unit-test run, archive, or IPA
  export has succeeded anywhere yet. The first GitHub Actions run is
  the first real Mac build; its log is the evidence. **Nothing in
  this repo claims otherwise.**
- **Swift compilation.** The Swift code was checked for structure
  (braces, `@main`, references) but never compiled. A type error
  would only surface in the first `validate` job on the runner.
- **shellcheck.** Not installed on this VM; scripts were checked with
  `bash -n` only. Run `shellcheck scripts/*.sh` on a machine that
  has it before treating the scripts as lint-clean.
- **Signing.** No certificate or provisioning profile exists, and
  none was created. The signed path is untested end-to-end until
  the five secrets are configured and a signed run is attempted.
- **Exact Xcode patch version on the runner.** Deliberately not
  pinned: `select-xcode.sh` discovers the newest Xcode 26.x at
  runtime. If GitHub removes all Xcode 26.x from the macos-26 image,
  the job fails loudly with a listing — that is the designed
  behaviour, not a silent fallback.

## First run to trust

After pushing, the first green run of **Actions → iOS Build** (push
to `main`, or manual dispatch with `app: boone`) is the acceptance
evidence: the log must show the selected Xcode version (26.x),
`BUILD SUCCEEDED` for the simulator validation, `** ARCHIVE
SUCCEEDED **` for the archive, and the `BooneApp-unsigned.ipa`
artifact downloadable from the run.
