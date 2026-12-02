# Operations

## Running a build

- **Push / pull request** builds the registry's `default_app` (`boone`).
- **Manual dispatch** takes `app` (slug), `build_unsigned`, `build_signed`,
  `export_method`, and `publish_release`. An empty `app` means `default_app`.
- A wrong slug fails in the `preflight` job in seconds, with the registered
  slugs printed — before any macOS minute is spent.

## Job graph

```
preflight (ubuntu-latest)  →  validate  →  test
                           ↘  package    →  release (dispatch + publish_release only)
```

`preflight` resolves the app once, validates the registry, runs the python test
suite and publishes `runner`, `project`, `scheme`, `bundle_id`, `ipa_name` and
friends as job outputs. `validate`, `test` and `package` run on
`needs.preflight.outputs.runner`, so the runner label comes from the registry.

## When a job is cancelled with no steps run

That is a runner-capacity cancel: the annotation reads *"The job was not
acquired by Runner of type hosted"*. Nothing was built. Re-run the same job.
If it repeats, set the repository variable `MACOS_RUNNER` to `macos-26-intel`
and re-run. Never `cancel-in-progress` an archive mid-upload.

## Artifacts

| Artifact | Contents | Retention |
| --- | --- | --- |
| `<ipa_name>` | the IPA | 30 days |
| `provenance-<slug>` | `provenance.json`, `provenance.md`, `<ipa>.sha256` | 30 days |

Uploads use `if-no-files-found: error`: a green job with no IPA is the failure
mode this system must never have.

## Verifying a downloaded build (any machine, no Xcode)

```bash
python3 scripts/verify-ipa.py <ipa_name>   # ZIP, Payload/<App>.app, arm64 iOS executable
shasum -a 256 -c <ipa_name>.sha256
unzip -p <ipa_name> 'Payload/*.app/Info.plist' > /tmp/i.plist
python3 -c 'import plistlib;print(plistlib.load(open("/tmp/i.plist","rb"))["CFBundleIdentifier"])'
# must equal provenance.json -> build.bundle_id
```

`provenance.json` also records the source commit, the licence and its SHA-256,
submodule commits, LFS object ids, the patch ledger with per-patch hashes, the
measured Xcode/SDK versions, and the run id.

## Releasing

Releases are off by default (D2). Dispatch with `publish_release: true`; the
`release` job — the only job with `contents: write` — creates tag
`build/<slug>/<run_number>` with the IPA, the manifest and its notes. Tags are
immutable by convention: one per run number.

## Signing

Unsigned builds need no secrets. A signed build needs `CERT_P12_BASE64`,
`CERT_PASSWORD`, `PROVISIONING_PROFILE_BASE64`, `TEAM_ID` (and optionally
`PROFILE_NAME`). `check-signing-secrets.sh` reports names only; missing material
is a notice for an unsigned build and a failure when `build_signed` is true.

GitHub cannot look up a secret by a computed name, so per-app prefixes
(`BETA_IOS_P12_BASE64`) only work where an environment injects those names;
the repository-wide names remain the fallback (D7).

## Failure playbook

| Symptom | Cause | Action |
| --- | --- | --- |
| `pin mismatch` | upstream force-pushed the pinned commit | review the new commit, update `source_ref` |
| `licence not verified` in CI | `licence_status` is not `verified` | read the licence, set it in the registry |
| `licence text changed` | same id, different text | review, re-run with `--accept-licence-change`, update `licence_sha256` |
| `built app has CFBundleIdentifier …` | an identifier is still overridden | search `PRODUCT_BUNDLE_IDENTIFIER`, `INFOPLIST_KEY_CFBundleIdentifier`, `export_presets.cfg` |
| `xcodebuild` hung | no timeout | each job has a timeout (validate 40, test 60, build 60 minutes) |
| `Simulator device failed to launch` / SpringBoard crash | hosted-simulator flake | the test job resets the device and retries once; inspect `build/unit-tests*.log` if it recurs |
| Unity lane refuses | disk or credentials | that is the intended experimental gate |

## Control Centre + iPhone path

Deploy the backend with `deploy/boone.service` behind `deploy/nginx-boone.conf`
or `deploy/Caddyfile`. Configure the iPhone app in **Settings** with the public
URL and `BOONE_CONTROL_TOKEN` (Keychain). Do not put `GITHUB_TOKEN` in the app.

### Large upload verification

```bash
BOONE_CONTROL_TOKEN=… python3 scripts/verify-large-upload.py \
  --base-url https://boone.example.com \
  --sizes $((350*1024*1024)),$((500*1024*1024))
```

A size is only “supported” on that host when the script reports
`sha256_match: true` and `verified: true`.

### Workspace builds

* `backend=github_actions` dispatches `.github/workflows/workspace-build.yml`
  after staging the project ZIP (draft release or `BOONE_PUBLIC_URL` direct URL).
  The workflow downloads/decrypts the bundle, runs
  `scripts/build-workspace.sh`, and uploads the verified IPA, `build.log`, and
  `provenance.json`. The server deletes the temporary draft release once the
  run is terminal.
* GitHub Actions secrets for this workflow: `BOONE_TRANSFER_SECRET` for
  `github_draft` transport, `BOONE_WORKER_TOKEN` for `direct_url`, and the
  signing secrets (`CERT_P12_BASE64`, `CERT_PASSWORD`,
  `PROVISIONING_PROFILE_BASE64`, `TEAM_ID`, and optionally `BUNDLE_ID` /
  `PROFILE_NAME`) for signed workspace builds.
* `backend=macos_worker` queues the job for `tools/boone_macos_worker.py` on a
  real Mac with Xcode.
* Success requires a stored IPA that passes `scripts/verify-ipa.py`.
