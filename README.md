# Boone — a reusable iOS build system

> **Build iOS apps on a cloud Mac. No Mac required. Sign the IPA yourself.**

Boone turns a public GitHub repository into an iOS build factory. GitHub spins
up a real Mac for the length of one job, runs Xcode 26, builds the app, and
hands back an `.ipa` file you download from your phone. You never own, rent or
maintain a Mac, and on a public repository the macOS minutes are free.

It is a *system*, not a single app:

- a working SwiftUI reference app (`BooneApp`, MVVM, with unit tests),
- one workflow that builds **any** app registered in `apps/registry.json` —
  adding an app never means editing YAML,
- legal source handling: public, licence-checked, pinned to an exact commit,
- ordered patches so your modifications are reviewable instead of hand-edited,
- signing only from GitHub Secrets, never from a file in the repo.

## How it works

```
push to main, or Actions → Run workflow
  └─ GitHub starts a macOS 26 runner (Apple Silicon, Xcode 26.x)
       ├─ validate:  repository checks → simulator build
       │             (no secrets: safe for forks)
       ├─ test:      unit tests on one simulator (its own job, own time)
       └─ package: fetch the pinned source → apply patches → archive
                     ├─ unsigned IPA   (default, no Apple account needed)
                     └─ signed IPA     (only if you asked and set 5 secrets)
  └─ artifact on the run: BooneApp-unsigned.ipa (30 days)
```

Booting a simulator is the slowest part of an Apple build, so the tests run
in their own job: a slow simulator cannot eat the time the archive job needs
to produce the IPA, and each job's log says exactly what failed.

## What you need

| Need | Notes |
| --- | --- |
| A GitHub account and this repository | **Public** repository = free, unlimited standard macOS runners |
| Source code for the app | This system builds from source — see Limitations |
| Apple Developer Program (£99/yr) | Only for a *signed* IPA (installing on a real iPhone, TestFlight, App Store). Not needed for unsigned builds, simulator builds or tests |
| Your certificate + provisioning profile | Only for the signed path; stored as GitHub Secrets |

No Mac. No paid CI service. No secrets in chat.

## Quick start — from an iPhone

1. Open the repository in Safari on your iPhone.
2. Tap **Actions** (you may need the desktop-style site: **aA → Request
   Desktop Website**).
3. Tap **iOS Build** → **Run workflow**.
   - `app`: `boone`
   - `build_unsigned`: `true`
   - `build_signed`: `false` unless you have set the signing secrets
4. Tap **Run workflow**, then open the new run and wait for both jobs to go
   green. A cold macOS run takes roughly 10–20 minutes.
5. Scroll to **Artifacts** at the bottom of the run page and tap
   `BooneApp-unsigned.ipa` to download it (Safari saves it to Files).

The run page URL looks like
`https://github.com/aroa73673-cmd/Boone/actions/runs/<number>` — bookmark it;
every build appears there.

## Where the IPA is

Artifacts are attached to each run, not to releases:

**Actions → iOS Build → the run → Artifacts → `BooneApp-unsigned.ipa`**

They are kept for 30 days. If the artifact is missing, the job failed *before*
uploading — read the red step, never assume the file is just hard to find. The
workflow and `build-ipa.sh` both fail loudly rather than report success without
a file.

## Unsigned vs signed

| | Unsigned IPA | Signed IPA |
| --- | --- | --- |
| Needs an Apple account | No | Yes (Developer Program) |
| Produced by default | Yes | Only if `build_signed: true` **and** all 5 secrets exist |
| Installs on an iPhone as-is | **No** | Yes, if the profile covers that device |
| Useful for | Archiving, inspecting, re-signing yourself, sideloading tools | TestFlight, Ad Hoc installs, App Store |

An unsigned IPA is a real, complete app bundle — it is simply not
cryptographically signed, so iOS refuses to install it. **Boone does not and
cannot sign it for you without your certificate.** Sign it with your own
certificate and provisioning profile (Sideloadly, Xcode on a borrowed Mac, or
any service you trust), then install.

## Adding an app

Full guide: [`docs/ADD-NEW-APP.md`](docs/ADD-NEW-APP.md). Short version:

```bash
./scripts/add-app.sh notesapp "Notes App" \
  --source-url https://github.com/example/notesapp \
  --source-ref 3f9a2c1d4b5e6f708192a3b4c5d6e7f8091a2b3c
./scripts/fetch-source.sh --app notesapp
```

The first command validates the slug, refuses a duplicate, creates
`apps/notesapp/` and appends exactly one entry to `apps/registry.json`. The
second fetches the pinned source **after checking its licence**. Then set the
app's `project` and `scheme` in the registry, set `status` to `active`, and run
the workflow with `app: notesapp`. Boone itself keeps building untouched.

### The registry is the only configuration

`apps/registry.json` holds every field the pipeline needs:

| Field | Meaning |
| --- | --- |
| `slug` | Stable identifier used by the workflow (`app: <slug>`) |
| `name` | Human name |
| `status` | `active` builds; anything else is refused with a clear error |
| `source_mode` | `local` (in this repo) or `remote` (fetched upstream) |
| `source_url` / `source_ref` | Public https repository and the exact tag/commit |
| `source_licence` | Recorded licence, checked on every fetch |
| `project` / `scheme` | What `xcodebuild` is pointed at |
| `bundle_id` | The app's identifier |
| `export_method` | `ad-hoc`, `development` or `app-store-connect` |
| `patches` | The numbered patch files expected for this app |
| `build_settings` | Extra `KEY=VALUE` settings applied to the archive |
| `permitted_overrides` | Settings the pipeline may override from a run input |

## Pinning a source version

A branch name is not a pin: `main` moves, and then a build you did not review
ships. Pin a tag or, better, a 40-character commit:

```json
"source_ref": "3f9a2c1d4b5e6f708192a3b4c5d6e7f8091a2b3c"
```

If a 40-character pin ever resolves to a different commit — an upstream
force-push — `fetch-source.sh` fails the build instead of silently compiling
different code.

To move a pin deliberately: **Actions → Fetch source**, with the app slug, the
new ref, and `update_pin: true`. It fetches, re-runs the licence check, and
opens a **pull request**. It never pushes to main and never builds unreviewed
source. The resolved commit and licence land in `apps/<slug>/SOURCE.md`.

## Adding modifications (patches)

Full guide: [`docs/PATCHES.md`](docs/PATCHES.md).

Patches live in `apps/<slug>/patches/` as `001-name.patch`, `002-name.patch`,
and are applied in numeric order before every build:

```bash
./scripts/apply-patches.sh --app notesapp --check   # verify only
./scripts/apply-patches.sh --app notesapp           # apply
./scripts/apply-patches.sh --app notesapp --reverse # undo
```

The numbering must start at 001 and be contiguous, and the file list must match
the app's `"patches"` array in the registry. The first failure stops the build
with the patch named — conflicts are never ignored, and a patch is never
applied twice.

## Running validation

```bash
./scripts/validate.sh
```

Checks structure, shell syntax (`bash -n`), JSON, the registry schema, workflow
YAML and structure, plist validity, the Xcode project, patch naming, and scans
for committed secrets. It needs no secrets and no Xcode, and it prints
`PASS` / `FAIL` / `SKIP` per check — a check it could not run is `SKIP`, never
`PASS`. It also runs as the first step of both workflow jobs.

## Signing (optional)

Details and troubleshooting: [`docs/SIGNING.md`](docs/SIGNING.md). In the repo:
**Settings → Secrets and variables → Actions → New repository secret**:

| Secret | Value |
| --- | --- |
| `CERT_P12_BASE64` | `base64 -i YourDistribution.p12` (certificate **with its private key**) |
| `CERT_PASSWORD` | The password you set when exporting the .p12 |
| `PROVISIONING_PROFILE_BASE64` | `base64 -i YourProfile.mobileprovision` |
| `TEAM_ID` | Your Apple Developer Team ID |
| `BUNDLE_ID` | The app's bundle ID, e.g. `com.boone.app` |
| `PROFILE_NAME` | *(optional)* profile name; read from the profile if unset |

Enforced by the scripts, not just documented:

- Secrets are read only inside the runner, decoded into `$RUNNER_TEMP`, and
  deleted when the job ends (the runner is destroyed afterwards anyway).
- If any secret is missing, the signed build **fails immediately with a named
  error** — it never gets halfway and dies in a keychain error.
- The signed job never runs on a pull request, so fork PRs cannot reach
  signing material.
- Never paste a certificate, password or token into chat, an issue or a file.
  If one leaks, revoke it in Apple Developer and rotate the secret.

## Avoiding unexpected charges

- **Keep the repository public.** Standard GitHub-hosted runners — including
  `macos-26` — are free and unlimited on public repositories. On a private
  repository the same macOS minutes are billed (and count against your included
  usage at roughly ten times the Linux rate).
- **Do not switch to `macos-26-large` / `-xlarge`.** Those are *larger* runners
  and are charged even on public repositories. This workflow uses `macos-26`
  only.
- **If macOS arm64 capacity is unavailable**, GitHub queues the job and then
  cancels it without running a step. Set the repository variable
  `MACOS_RUNNER` to `macos-26-intel` (Settings → Secrets and variables →
  Actions → **Variables**) to use the Intel macOS 26 image instead — same
  Xcode 26, also a free standard runner. Remove the variable to go back to
  `macos-26`. Never set it to a `-large` or `-xlarge` label.
- **No paid services.** Nothing here calls a paid API. The only optional money
  in the whole system is Apple's Developer Program, and only if you want a
  signed IPA.
- **Artifacts expire after 30 days**, so storage cannot accumulate quietly.
- Check **Settings → Billing** if you ever make the repository private.

## Project layout

```
BooneApp/                    SwiftUI iPhone control app (MVVM, real API client)
BooneAppTests/               XCTest unit tests
BooneApp.xcodeproj/          Xcode project (iOS 17+, Swift 6)
apps/
  registry.json              single source of truth for every registered app
  boone/                     the reference app's patches/ and notes
tools/
  boone_control_centre.py    authenticated HTTP API + web UI
  boone_storage.py           chunked/resumable private uploads (default 2 GiB)
  boone_workspace.py         editable workspaces, snapshots, IPA patching
  boone_builds.py            real build jobs (GitHub Actions / macOS worker)
  boone_macos_worker.py      claims builds on a Mac with Xcode
  boone_analyzer.py          IPA/ZIP/Xcode inspection
  boone_ai.py                AI inspect / propose / apply / diagnose
.github/workflows/
  ios-build.yml              registry validate → fetch → patch → archive → IPA
  workspace-build.yml        uploaded/modified workspace → Xcode → IPA
  fetch-source.yml           licence-gated pin update, as a pull request
scripts/
  validate.sh                repository checks (no secrets, no Xcode)
  build-workspace.sh         macOS Xcode build for uploaded workspaces
  verify-large-upload.py     live 350/500 MiB+ chunked upload proof
  verify-ipa.py              IPA structure / Mach-O checks
deploy/                      systemd + nginx/Caddy templates for large uploads
docs/
  STORAGE.md                 upload limits, chunking, proxy requirements
  CONTROL-CENTRE.md          API surface and auth
  OPERATIONS.md              runbooks
  SIGNING.md                 signing, step by step
RESEARCH.md                  sources for the platform claims
```

## The iPhone app

`BooneApp` is a real SwiftUI control surface for the Boone backend:

- **Dashboard** — backend health, storage, signing readiness, upload entry.
- **Apps** — live `/api/catalog` with search, sorting, favourites.
- **Workspace** — import uploads, edit source/config/assets, AI proposals, start builds.
- **Builds** — real jobs, logs, cancel, artifact download with local SHA-256 verify.
- **Settings** — server URL + Keychain control token, unsigned/signed defaults.

MVVM throughout: views load nothing, view models own state, services own HTTP.
There are no production sample jobs or simulated build progress paths.
Unit tests cover the models and view models. It exists to prove the pipeline
end to end and to be copied.

## Limitations — read before planning around this

1. **A closed-source App Store app cannot be rebuilt 1:1 from its IPA.** An IPA
   contains a compiled, encrypted binary — not source, not comments, not
   SwiftUI structure. This system builds from source: open-source apps, your
   own apps, or a new app written to match behaviour.
2. **An unsigned IPA does not install on its own.** It must be signed with a
   certificate and provisioning profile first.
3. **No Mac means no interactive Simulator.** The pipeline builds and runs unit
   tests in the simulator; you cannot click around in it.
4. **Apple's rules move.** Xcode 26 / iOS 26 SDK has been required for App
   Store Connect since 28 April 2026, with the iOS 27 SDK announced for April
   2027. The repo pins the Xcode major version in one place
   (`XCODE_MAJOR: '26'`) and prints the exact version in every log, so bumping
   it is a one-line change. See `RESEARCH.md`.
5. **GitHub's macOS capacity is not infinite.** Jobs can queue and eventually be
   cancelled without ever starting (*"The job was not acquired by Runner of type
   hosted"*). That is capacity, not a broken repo: re-run the job.
6. **One signing identity per repository.** A second app needs its own profile
   for its own bundle ID, swapped into the same five secrets.

## Common errors

| What you see | Cause | Fix |
| --- | --- | --- |
| Job cancelled, no steps ran, *"not acquired by Runner of type hosted"* | GitHub had no macOS arm64 capacity | Re-run the job, or set the repository variable `MACOS_RUNNER=macos-26-intel` (nothing was built either way) |
| *"App 'x' is not in apps/registry.json"* | Slug typo, or the app was never registered | Run `./scripts/add-app.sh`, or fix `app:` in the run |
| *"has no project/scheme yet (status: ...)"* | Registered but not finished | Set `project`, `scheme` and `status: active` in the registry |
| *"no licence file found"* | Upstream has no licence | Not buildable: ask the author, or choose another project |
| *"detected GPL-3.0 ... will not build it"* | Copyleft licence | Not shippable through the App Store; choose a permissive project |
| *"upstream licence changed"* | The pin moved to a differently licensed commit | Read the new licence, then re-run with `--allow-licence` |
| *"pin mismatch"* | A 40-char pin no longer resolves to the same commit | Investigate the upstream rewrite; do not bypass it |
| *"patch ... failed to apply"* | The pinned source moved, or the patch was edited | Re-fetch, rebase the patch, bump its number |
| *"Could not find a destination ... Simulator"* | Runner image changed its device names | The workflow picks a device at run time; re-run and check the "Using simulator" line |
| *"No codesigning identity found"* | `.p12` has no private key, or the certificate expired | Re-export the .p12 with its key; check expiry |
| Artifact missing but jobs green | Should be impossible — upload uses `if-no-files-found: error` | Open the run log and the verification step; report it |
| *"build_signed was requested but signing secrets are missing"* | Not all five secrets are set | Set them (docs/SIGNING.md) or run `build_signed: false` |

## Licence

No licence file is included. All rights are reserved by the author until one is
added. If you publish this repository for others to reuse, add a licence (MIT
or Apache-2.0 fit this code) — and note that the licence of an *app you build*
is whatever its upstream licence says, which `fetch-source.sh` records in
`apps/<slug>/SOURCE.md`.

## Quick start (current)

```bash
./scripts/preflight.sh                 # is this machine ready?
python3 scripts/resolve-app.py boone    # what would be built, and on which runner
./scripts/run-tests.sh                  # Python test suite (stdlib only)
./scripts/validate.sh                   # repository validation
```

Builds run in GitHub Actions. Push to `main` builds the registry's
`default_app`; dispatch the workflow to choose an app, signed or unsigned, and
whether to publish a release. Every build that produces an IPA also produces a
provenance manifest — see `docs/OPERATIONS.md` for verification commands.

## What is not supported

- **Unreal Engine** — dropped. Its source needs an Epic-linked account and does
  not fit a standard runner (`docs/ENGINES.md`).
- **Unity** — experimental. The lane refuses rather than pretending.
- **Closed-source apps / private repos** — out of scope by design: fetching is
  credential-free https only, so a private repo fails fast.
- **Copyleft licences** — refused (fail-closed).
- **Signing** requires your own certificate and profile; this repository never
  contains one.
