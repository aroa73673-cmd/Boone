# Signing — how to get a signed IPA

## The short version

A **signed** IPA is produced only when all five secrets below are
set in the repository. Without them, the workflow still builds and
exports an **unsigned** IPA, and the signed job is skipped with a
clear message. You sign the unsigned IPA yourself on your iPhone
with your own signing — Boone never holds your certificates.

## What you need first

- An Apple Developer Program membership ($99/year). Only Apple sells
  this; no build system replaces it.
- A distribution certificate **with its private key**, and a
  provisioning profile for the app's bundle ID, created in
  Apple Developer → Certificates, Identifiers & Profiles.
  - Certificate type: **Apple Distribution** (for ad-hoc /
    App Store Connect) or **Apple Development** (for development).
  - The profile's **name** is the name Apple shows it under — not
    the filename. The workflow reads it from the profile itself if
    you do not set `PROFILE_NAME`.

## Step 1 — Export the certificate as .p12

On a Mac (borrow one, or use a cloud Mac for this one-time step):

1. Open **Keychain Access** → select your distribution certificate
   (the one with the private key — it must show a key underneath it).
2. Right-click → **Export** → format **.p12**, set a strong password.
3. Keep the .p12 and its password safe. If the .p12 ever leaks,
   revoke the certificate in Apple Developer and make a new one.

## Step 2 — Download the provisioning profile

In Apple Developer → Profiles, download the `.mobileprovision` file
for the app's bundle ID.

## Step 3 — Base64-encode both files

```bash
base64 -i YourDistribution.p12 | pbcopy        # macOS
base64 -i YourProfile.mobileprovision | pbcopy  # macOS
# On Linux: base64 -w0 file (then copy the single line of output)
```

The base64 text is what goes into GitHub Secrets — never the raw
files, and never paste either value into chat, an issue, or a file.

## Step 4 — Add the five secrets

Repo → **Settings → Secrets and variables → Actions →
New repository secret**:

| Secret | Value |
| --- | --- |
| `CERT_P12_BASE64` | base64 of the .p12 |
| `CERT_PASSWORD` | the .p12 password from Step 1 |
| `PROVISIONING_PROFILE_BASE64` | base64 of the .mobileprovision |
| `TEAM_ID` | your Apple Developer Team ID (Membership → Team ID) |
| `BUNDLE_ID` | the app's bundle ID, e.g. `com.boone.app` |
| `PROFILE_NAME` | *(optional)* profile name as shown by Apple; if unset, the workflow reads it from the profile |

## Step 5 — Run a signed build

**Actions → iOS Build → Run workflow**, with:

- `app`: `boone` (or your app's slug)
- `build_unsigned`: `true`
- `build_signed`: `true`
- `export_method`: `ad-hoc` (install on registered devices),
  `development` (your own devices), or `app-store-connect`
  (TestFlight / App Store).

Download `BooneApp-signed.ipa` from the run's artifacts.

## What happens inside the job

1. `scripts/setup-signing.sh` checks every secret is present and
   non-empty **before** decoding anything (a missing GitHub secret
   becomes an empty string, and decoding that would fail cryptically
   later).
2. It decodes the .p12 and profile into `$RUNNER_TEMP`, creates a
   temporary keychain with a random password, imports the .p12 with
   `security import -T /usr/bin/codesign`, and sets the key partition
   list so `codesign` works without an interactive prompt.
3. It installs the profile under
   `~/Library/MobileDevice/Provisioning Profiles/<UUID>.mobileprovision`.
4. `scripts/build-ipa.sh --signed` archives with manual signing and
   exports with a generated `ExportOptions.plist` (method, team,
   bundle ID → profile name).
5. On exit — success or failure — decoded files are deleted, and the
   runner itself is destroyed after the job.

## If the signed build fails

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `build_signed was requested but signing secrets are missing` | A secret is not set (or set on the wrong repo/environment) | Check all five secrets exist in this repo's Actions secrets |
| `No codesigning identity found in the keychain` | The .p12 has no private key, or the certificate expired | Re-export the .p12 **with** its private key; check expiry in Apple Developer |
| `errSecInternalComponent` / `User interaction is not allowed` | Keychain locked or imported without a partition list | This is a bug in `setup-signing.sh` — report it with the log |
| `No provisioning profile found` / profile mismatch | Bundle ID, team, capabilities or certificate do not match the profile | The profile must be for exactly this bundle ID and must contain this certificate |
| `The certificate has expired` | Distribution certificates expire after a year | Create a new certificate + profile, update the secrets |
| Signed job skipped with a `::notice::` | One or more secrets missing | That is the designed behaviour — set the secrets or run unsigned only |

## Safety rules

- Never paste a certificate, password, .p12, profile or token into
  chat, an issue, a pull request, or any file in this repo.
- If a secret ever leaks, revoke it in Apple Developer, generate a
  new one, and update the GitHub Secret. Rotating a secret is a
  two-minute job; cleaning up a leaked one is not.
- Signing never runs on pull requests from forks — forks receive no
  secrets. This is by design.
