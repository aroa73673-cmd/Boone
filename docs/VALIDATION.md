# Validation

```bash
./scripts/validate.sh
```

The validator runs anywhere — the macOS runner, Linux, WSL — needs no
secrets, no network and no Xcode, and exits non-zero if anything fails. It
prints one `PASS` / `FAIL` / `SKIP` line per check.

**A skipped check is never reported as a pass.** A validator that claims
success for work it did not do is worse than no validator, so anything that
cannot run (no YAML parser installed, no `gitleaks`, not a git checkout) is
printed as `SKIP` and counted separately.

## What it checks

| Area | Checks |
| --- | --- |
| Structure | Every expected file and directory exists |
| Shell | `bash -n` on every script, strict mode (`set -euo pipefail`), executable bit |
| JSON | Every `*.json` file parses |
| Registry | Required keys, slug format, unique slugs and bundle IDs, valid `source_mode` / `export_method`, https source URLs for remote apps, a `source_ref` for remote apps, patch names, `build_settings` and `permitted_overrides` types, `default_app` registered, every `apps/<dir>` registered, every active app's project exists |
| Workflow YAML | Both workflows parse (PyYAML, or Ruby's Psych as a fallback) |
| Workflow structure | `validate` + `package` jobs, both on the registry's runner, `package` depends on `validate` and is gated off `pull_request` and off the `test-only` lane, `workflow_call` trigger present, `lane`/`retention_days` inputs, `retention_days` default numeric 1–90, `actions/upload-artifact@v4`, `if-no-files-found: error`, top-level `permissions: contents: read`, no `secrets.` anywhere in the `validate` job, every script actually called, and no bad `${{ env.* }}` hand-off |
| Plists | `plutil -lint` (or `plistlib`), and the signed template still contains only `__PLACEHOLDER__` values |
| Xcode project | Balanced braces/parens, every `.swift` on disk compiled by a target, every file reference on disk, required build settings, a non-empty `TEST_HOST` for the test target |
| Patches | Names match `NNN-name.patch`, numbering is contiguous from `001`, and the registry's `"patches"` array matches the directory exactly |
| Secrets | Private-key blocks, GitHub tokens, AWS keys, Slack tokens, Google API keys, inline base64 signing material, and any tracked `.p12` / `.mobileprovision` / `.pem` / `.key` / `.cer` / `.env` |
| Docs | Required documents exist and are not stubs |

## Secret scanning

Two layers:

1. **Built-in pattern scan** (always runs). The patterns are assembled from
   fragments inside the script so the scanner's own source cannot trigger it.
   On a hit it prints the *file name only* and never the matched value.
2. **Gitleaks** (runs when installed, otherwise reported as `SKIP`). It is
   free and open source; if it is on the machine the validator uses it with
   `--redact`:

   ```bash
   gitleaks detect --no-banner --redact --source .
   ```

No scanner is proof of absence. The rules that actually keep secrets out of
this repository are: signing material only ever arrives through GitHub
Secrets, it is decoded into `$RUNNER_TEMP` and deleted on exit, `.gitignore`
blocks the file types, and the validator fails if one is ever tracked.

## Status of this repository

Honest, per area. "Not tested" means exactly that — not "should be fine".

| Area | Status | Evidence |
| --- | --- | --- |
| Repository structure, scripts, JSON, registry schema | **PASS** | `./scripts/validate.sh` output |
| Workflow YAML + structure | **PASS** | same run (YAML parsed by PyYAML/Ruby) |
| Plists, `project.pbxproj` | **PASS** | same run |
| Patch naming/order | **PASS** | same run (no patches present yet) |
| Secrets scan | **PASS** | same run |
| Patch engine behaviour (apply, double-apply guard, failure detection) | **PASS** | exercised in a scratch copy — see the section below |
| App scaffolding (`add-app.sh`) | **PASS** | exercised in a scratch copy |
| macOS build, simulator build, unit tests, archive, IPA export | **see the Actions run** | this can only be verified on a macOS runner; the validator cannot and does not claim it |
| Signed IPA | **NOT TESTED** | requires an Apple Developer certificate and profile, which are not configured |

## What was exercised outside a real build

In a throwaway copy of the repository:

- `add-app.sh` created an app directory and exactly one registry entry, and a
  second run with the same slug exited non-zero without touching anything.
- A numbered patch was applied to a clean tree, the change appeared in the
  working tree, and a second run skipped it instead of applying it twice.
- A deliberately wrong patch was rejected with a non-zero exit and no further
  patches were applied.
- `apply-patches.sh --reverse` restored the clean tree.

These prove the mechanics. They do **not** prove that a patched app compiles —
only a macOS build can show that, and that run is the evidence.

## Reading the Actions result

A green `Validate` job means: Xcode 26 was selected (the version is printed),
the repository validated, the simulator build succeeded and the unit tests
passed. A green `Build IPA` job means an unsigned `.ipa` was produced,
verified as a valid ZIP with `Payload/<App>.app`, and uploaded as an artifact.

If a job is cancelled before any step runs, with the annotation *"The job was
not acquired by Runner of type hosted"*, that is GitHub's macOS arm64 runner
capacity — not a fault in this repository. Re-run the job.

## Static checks added by this implementation

`scripts/validate.sh` now delegates the registry schema to
`scripts/validate-registry.py` and checks, on top of the existing V-checks:

| Id | Check |
| --- | --- |
| V1-V7 | Registry v2/v3 shape, status, build type, runner allow-list, licence status/hash, re-identification, dependency command allow-list |
| V8 | `preflight`, `validate`, `test`, `package`, `release` jobs exist with the right dependencies, and `workflow_call` is present |
| V9 | `preflight` resolves with `scripts/resolve-app.py`; no inline Python resolver remains |
| V10 | `rewrite-bundle-id.sh` before the archive, `--verify` after it |
| V11 | `write-provenance.sh` runs in the build job and provenance is uploaded with `if-no-files-found: error` |
| V18 | New files exist (rewriter, provenance, signing check, lanes, docs) |

Static validation proves the repository is coherent. It cannot prove an app
compiles; that is a run's job.

## Status matrix

| Capability | Evidence |
| --- | --- |
| Unsigned IPA for `boone` | run 46511819935 (#14), commit 1db1d59, artifact 88715 bytes |
| Registry v3 + resolution | 80 stdlib tests, `validate.sh` PASS |
| Bundle-id rewrite + archive verify | 9 tests; real-repo `--check` clean |
| Provenance | 8 tests; shell refuses without an IPA |
| Engine lanes | 7 tests (gating, gates); no engine IPA produced yet |
| Unity | experimental; lane refuses |
| Unreal | dropped; every path refuses |
