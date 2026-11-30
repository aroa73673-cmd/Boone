# Adding an app

The rule is simple: **an app is a registry entry plus a project — never a
workflow edit.** Everything below happens without opening
`.github/workflows/ios-build.yml`.

There are two kinds of app:

| Kind | `source_mode` | Meaning |
| --- | --- | --- |
| Local | `local` | The source is in this repository (like `boone` itself, or a project you added under `apps/<slug>/`) |
| Remote | `remote` | The source is a public upstream repository, pinned to a tag or commit and fetched at build time |

## Step 1 — Register the app

```bash
# Local app (you will add its Xcode project yourself)
./scripts/add-app.sh mycoolapp "My Cool App"

# Remote app (public upstream repository, pinned)
./scripts/add-app.sh notesapp "Notes App" \
  --source-url https://github.com/example/notesapp \
  --source-ref 3f9a2c1d4b5e6f708192a3b4c5d6e7f8091a2b3c
```

The script:

- validates the slug (`lowercase`, digits, dashes) and refuses a slug that
  already exists — in the registry *or* on disk;
- creates `apps/<slug>/` with `README.md`, `patches/` and `src/`;
- appends exactly one entry to `apps/registry.json` and leaves every other app
  untouched;
- re-reads the registry to prove it is still valid JSON;
- never overwrites existing source, and never edits the workflow.

Options: `--bundle-id`, `--source-url`, `--source-ref`, `--scheme`,
`--project`, `--export-method`.

## Step 2 — Give the app a project and a licence-checked source

**Local apps:** put the Xcode project in place, then set `project` and
`scheme` in `apps/registry.json`.

**Remote apps:** fetch it. This is where the licence gate runs:

```bash
./scripts/fetch-source.sh --app notesapp
```

It refuses to continue when:

- the repository is not publicly reachable (no credentials are ever used);
- there is **no licence** (that means "all rights reserved" — it cannot
  legally be redistributed);
- the licence is unrecognised and a human has not confirmed it;
- the licence is GPL, AGPL or LGPL (copyleft is incompatible with App Store
  and TestFlight distribution, because Apple's terms add restrictions the
  licence forbids);
- the licence **changed** since it was last reviewed;
- a 40-character pin no longer resolves to the same commit;
- the source contains no `.xcodeproj`, `.xcworkspace` or `Package.swift`.

Acceptable without any extra step: MIT, Apache-2.0, BSD-2-Clause,
BSD-3-Clause, ISC, MPL-2.0, Unlicense, 0BSD, Zlib.
Anything else needs a deliberate `--allow-licence <SPDX-ID>` after you have
read the licence.

The result is written to `apps/<slug>/SOURCE.md`: URL, pinned ref, resolved
commit, licence and fetch time. That file is the audit trail, and it is
committed — so the repository always states exactly which code it builds.

## Step 3 — Point the registry at the real project

```json
{
  "slug": "notesapp",
  "name": "Notes App",
  "status": "active",
  "source_mode": "remote",
  "source_url": "https://github.com/example/notesapp",
  "source_ref": "3f9a2c1d4b5e6f708192a3b4c5d6e7f8091a2b3c",
  "source_licence": "MIT",
  "project": "apps/notesapp/src/NotesApp.xcodeproj",
  "scheme": "NotesApp",
  "bundle_id": "com.example.notesapp",
  "export_method": "ad-hoc",
  "patches": [],
  "build_settings": { "IPHONEOS_DEPLOYMENT_TARGET": "17.0" },
  "permitted_overrides": ["CURRENT_PROJECT_VERSION"]
}
```

Use the paths `fetch-source.sh` printed (they are inside the fetched tree).
`status` must be `active` before the workflow will build the app.

## Step 4 — Modify it (optional)

Put numbered patches in `apps/<slug>/patches/` and list them in the registry's
`"patches"` array. Format, ordering and failure behaviour are in
[`PATCHES.md`](PATCHES.md).

## Step 5 — Validate and build

```bash
./scripts/validate.sh
```

Then, from an iPhone if that is all you have: **Actions → iOS Build → Run
workflow → app: `notesapp`**. The validate job builds and tests it on the
simulator; the build job produces the IPA. Each run builds exactly one app, so
a broken second app cannot break the first.

## Signing a second app

Signing is per bundle ID. The five secrets are repo-wide, which is a known
limitation of the current model: a second app needs either

- the same distribution certificate plus a provisioning profile for its own
  bundle ID, swapping `PROVISIONING_PROFILE_BASE64` / `PROFILE_NAME` /
  `BUNDLE_ID` before the run, or
- per-app signing via GitHub Environments (the planned v2 improvement).

Unsigned builds need none of this.

## Checklist

- [ ] `./scripts/add-app.sh` run; `apps/<slug>/` exists
- [ ] Remote: `./scripts/fetch-source.sh --app <slug>` succeeded and
      `apps/<slug>/SOURCE.md` records a licence and a commit
- [ ] `project`, `scheme`, `bundle_id` set; `status` is `active`
- [ ] `./scripts/validate.sh` passes
- [ ] Workflow run with `app: <slug>` is green, artifact downloaded
- [ ] `boone` still builds (run with `app: boone`)

## What not to do

- Do not copy `.github/workflows/ios-build.yml` per app. One workflow, many
  apps — that is the point of the registry.
- Do not commit `.p12`, `.mobileprovision`, certificates, keys or `.env`
  files. `.gitignore` blocks them and the validator fails if one is tracked.
- Do not commit fetched source into `apps/<slug>/src/` — it is ignored on
  purpose. The pin and `SOURCE.md` are the record.
- Do not build closed-source App Store apps from their IPA. An IPA contains a
  compiled, encrypted binary, not source. See the README's limitations.
