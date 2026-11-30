# Architecture

## The problem this solves

Aro has an iPhone, no Mac, and wants to modify iOS apps/games, build
IPAs, and sign them himself. Xcode runs only on macOS, so the build has
to happen on a Mac somewhere. This repo makes that Mac a disposable
GitHub Actions runner, and makes the whole pipeline repeatable for any
app — not a one-off script for one app.

## Design principles

1. **Source in, IPA out.** The system builds from source code. It
   does not pretend to rebuild closed-source App Store apps from an
   IPA (impossible to do faithfully — see README → Limitations).
2. **No Mac owned, no paid CI by default.** Public repo → free
   GitHub macOS minutes. The only unavoidable Apple cost is the
   $99/year Developer Program, and only for signed distribution.
3. **Unsigned is the default.** Every build produces an unsigned IPA
   without any account or secret. Signing is an opt-in second path.
4. **Secrets never touch the repo.** Certificates and profiles live
   only as GitHub Secrets, are decoded into `$RUNNER_TEMP` inside the
   job, and are deleted when the job ends. The runner is destroyed
   after the job anyway.
5. **Fail loudly, early, with the fix in the message.** A missing
   secret, a missing Xcode, or an unregistered app stops the job with
   a named error and a pointer to the doc that fixes it — never a
   cryptic failure ten steps later.
6. **Pin the platform, discover the patch version.** `macos-26` is
   pinned; the exact Xcode 26.x is discovered at runtime by
   `scripts/select-xcode.sh`. GitHub changes installed patch versions
   without notice; hard-coding `Xcode_26.3.app` would break silently.

## Components

```
apps/registry.json          <- THE single source of truth: every field the
                               pipeline needs, for every app
  apps/<slug>/README.md     <- what this app is
  apps/<slug>/SOURCE.md     <- generated: licence, URL, pinned ref, resolved commit
  apps/<slug>/patches/      <- numbered modifications (001-*.patch)
  apps/<slug>/src/          <- fetched upstream source (git-ignored)
BooneApp/ + BooneApp.xcodeproj
                            <- reference app (the pattern every app copies)
.github/workflows/
  ios-build.yml             <- validate -> fetch -> patch -> archive -> IPA
  fetch-source.yml          <- inspect a ref, open a PR that moves the pin
scripts/
  validate.sh               <- repository checks; no secrets, no Xcode needed
  select-xcode.sh           <- newest Xcode 26.x, or a loud failure
  fetch-source.sh           <- public-only fetch, licence gate, commit pinning
  apply-patches.sh          <- ordered patches, stop on first failure
  setup-signing.sh          <- temp keychain + .p12 + profile, secrets only
  build-ipa.sh              <- archive + export (unsigned Payload zip /
                               signed -exportArchive)
  add-app.sh                <- register a new app without editing YAML
config/ExportOptions-*.plist
                            <- templates only; real plist is generated at build time
docs/PATCHES.md             <- patch format, order, review, removal
```

### Why there is no `apps/<slug>/config.json`

The app configuration lives in **one** place: `apps/registry.json`. An earlier
draft kept a per-app `config.json` as well, but two copies of the same facts
drift — and when they drift, the workflow builds something nobody reviewed.
The per-app directory holds only what is genuinely app-specific: the notes
(`README.md`), the patches, and the fetched source. The registry defines the
app; `apps/<slug>/README.md` explains it.

## Data flow

```
push / workflow_dispatch (app slug)
  → validate job:  resolve app from registry
                    → validate.sh (structure, schema, YAML, secrets)
                    → if the app's source is remote: fetch-source.sh
                    → apply-patches.sh
                    → xcodebuild build (Simulator, unsigned, no device boot)
  → test job:      xcodebuild test on one concrete simulator ('generic'
                    cannot run tests). Separate job so a slow simulator boot
                    cannot consume the validation budget.
  → build-ipa job: resolve app from registry
                    → fetch the pinned source + apply patches
                    → check signing secrets (presence only, no decoding)
                    → if signed requested: setup-signing.sh
                    → build-ipa.sh --unsigned  → build/<Scheme>-unsigned.ipa
                      (verified as a real ZIP with Payload/<App>.app)
                    → build-ipa.sh --signed    → build/export/*.ipa
                    → upload-artifact (30-day retention)
  → fetch-source.yml (manual): inspect a new ref, licence-check it, and open a
                    pull request that moves the pin. Never pushes to main.
```

The two jobs are separate on purpose: validation runs on every pull
request (including forks, which get no secrets), while the archive job
runs only on push to `main` and manual dispatch.

## Why not fastlane?

fastlane's `gym`/`pilot` wrap the same two `xcodebuild` commands.
Keeping the raw commands in `scripts/build-ipa.sh` makes the pipeline
readable without Ruby/Bundler, debuggable from the log alone, and free
of a third-party dependency. fastlane can be layered on later without
changing the project, the registry, or the signing model.

## Why not Xcode Cloud?

Xcode Cloud gives 25 free compute hours/month with the Developer
Program, but it must be configured from inside Xcode — which needs a
Mac at least once. That defeats the purpose for a user with no Mac.
See `RESEARCH.md` §9.

## Why a registry instead of one workflow per app?

One workflow, many apps. Adding an app means adding a registry entry
and a project — never editing the workflow, never duplicating YAML.
The workflow resolves the app slug at runtime, so a broken second app
cannot break the first app's build: each run builds exactly one app.

## Decisions log

| Decision | Why | Revisit when |
| --- | --- | --- |
| `macos-26` pinned | Reproducible; `macos-latest` moves | GitHub retires macos-26 |
| `MACOS_RUNNER` variable, default `macos-26` | GitHub's arm64 macOS pool intermittently fails to allocate a machine and cancels the job after ~15 minutes with no step run. The variable switches to `macos-26-intel` (same image, same Xcode 26, free) without editing YAML; unset, the label is `macos-26` | GitHub fixes arm64 capacity |
| Xcode 26.x discovered at runtime | Patch versions change without notice | Xcode 27 becomes mandatory (Apr 2027) |
| Unsigned IPA via Payload zip | `-exportArchive` is designed to sign | A future Xcode changes archive layout |
| Manual signing only in CI | Automatic signing + `-allowProvisioningUpdates` silently creates certificates | Team adopts fastlane match |
| No TestFlight upload by default | Needs an App Store Connect API key; the signed IPA is the handoff point | User wants TestFlight |
| Deployment target iOS 17.0 | Above Apple's minimum (iOS 13); Swift 6 + modern SwiftUI | User needs older devices |
| Swift 6, MVVM, ObservableObject | Modern, testable, familiar | — |
| Registry is the only app configuration | Two copies drift; drift builds unreviewed code | Never — this is a correctness decision |
| Licence gate inside `fetch-source.sh`, not in the reviewer's head | A missing licence means "all rights reserved"; copyleft cannot ship through the App Store | A build system that can legally distribute GPL apps |
| Patches instead of editing fetched source | The upstream copy must stay pristine; changes must be reviewable | The app diverges too far to keep tracking upstream (fork instead) |
| `xcodebuild test` picks a real simulator at run time | `generic/platform=iOS Simulator` builds but cannot run tests | — |

## Threat model (short)

- A leaked secret in this repo would be public (the repo is public).
  Mitigations: `.gitignore` blocks `.p12` / `.mobileprovision` /
  keys; the workflow never prints secrets; `setup-signing.sh`
  deletes decoded material; the runner is ephemeral.
- A malicious pull request cannot steal signing secrets: the signed
  job does not run on `pull_request`, and fork PRs receive no secrets.
- The unsigned IPA is not a trust boundary: anyone can build it, and
  it cannot install without re-signing.
- Supply chain: a remote app is built from a pinned commit recorded in
  `SOURCE.md`, not from a moving branch. A 40-character pin that resolves to a
  different commit fails the build, so a force-push upstream cannot silently
  change what is compiled.
- Licensing: `fetch-source.sh` refuses missing, unknown, changed and copyleft
  licences before a single line compiles. Accepting one is a deliberate
  `--allow-licence` decision, never a default.
- Runner capacity is not a security control: if a job is cancelled before it
  starts ("not acquired by Runner of type hosted"), nothing ran. Re-run it, or
  switch `MACOS_RUNNER` to `macos-26-intel`. Never treat a cancelled job as a
  passing one, and never point `MACOS_RUNNER` at a charged `-large` label.

## Preflight, provenance and lanes (added by this implementation)

`preflight` runs on `ubuntu-latest` and is the only place that resolves the
app. It parses `apps/registry.json` through `scripts/registry_lib.py` (v2 and
v3), validates the schema, runs the python test suite, refuses an unsupported
build type, and publishes the runner label and identity outputs every macOS job
consumes. `validate`, `test` and `build-ipa` depend on it and run on
`needs.preflight.outputs.runner`.

The bundle identifier is rewritten in an allow-list of project files before any
`xcodebuild`, and the archived product is verified afterwards: the shipped
bundle, not the project file, is what a provisioning profile must match.

Provenance is mandatory in the build job: `write-provenance.sh` refuses without
an IPA, a commit or a measured Xcode, and the manifest is uploaded with
`if-no-files-found: error`. Engine work lives in `scripts/lanes/` so the xcode
path stays unchanged.

## Decisions log

| Id | Decision | Where |
| --- | --- | --- |
| D1 | Artifact retention stays 30 days | `ios-build.yml` upload steps |
| D2 | Releases only on request (`publish_release: false` default) | `release` job |
| D3 | Unreal blocker accepted, not bypassed | registry, `resolve-app.py`, `preflight.sh`, `docs/ENGINES.md` |
| D4 | Unity stays blocked/experimental until a measured build exists | `lanes/unity.sh`, registry `unity_licence_confirmed` |
| D5 | Copyleft licences refused (fail-closed) | `fetch-source.sh` |
| D6 | No project licence added | repository root |
| D7 | Signing secrets stay repository-wide; prefixes are a fallback | `check-signing-secrets.sh`, `docs/OPERATIONS.md` |
| D8 | Actions stay on v4 majors until a dedicated tested bump | both workflows, `validate.sh` |
