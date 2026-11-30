# Patches for `boone`

This directory is intentionally empty: the reference app needs no
modifications.

Add patches here when you need to change an app's fetched source without
editing the upstream copy. Files are named `001-something.patch`,
`002-something.patch`, and so on, and are applied in numeric order by
`./scripts/apply-patches.sh --app boone`.

Every patch must also be listed in the app's `"patches"` array in
`apps/registry.json`, so the expected set is reviewable in the diff.

Full rules, including how to create, test and remove a patch, are in
[`docs/PATCHES.md`](../../../docs/PATCHES.md).
