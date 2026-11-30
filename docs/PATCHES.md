# Patches — numbered, ordered, reviewable modifications

A patch is how you change an app whose source you do not own. Instead of
editing the fetched copy (which is thrown away and re-fetched on every build),
you write the change down as a numbered patch file. The upstream source stays
pristine, and every modification is visible in a diff.

## Where patches live

```
apps/<slug>/patches/
  001-rename-app.patch        applied first
  002-add-onboarding.patch    applied second
  …
```

and each app's entry in `apps/registry.json` lists the files it expects:

```json
"patches": ["001-rename-app.patch", "002-add-onboarding.patch"]
```

The registry list and the directory must match exactly. `scripts/validate.sh`
and `scripts/apply-patches.sh` both refuse a mismatch, so a patch cannot be
added to the tree without appearing in the diff anyone reviews.

## Naming rules (enforced, not advisory)

- `NNN-lowercase-name.patch` — three digits, a dash, lowercase letters,
  digits, dots, dashes or underscores, ending in `.patch`.
- Numbering starts at `001` and is **contiguous**. A gap is an error: it means
  a patch was deleted, renamed, or never committed.
- Never renumber or edit a patch that has already been used in a build you
  kept. Add `00N+1-…` instead. Renumbering makes two different builds claim
  the same history.

## Order

Patches are applied in **numeric order**, which is why the zero-padding
matters: `010` must sort after `009`. Applying is deterministic — the same
source commit plus the same patch set always produces the same tree.

## Creating a patch

1. Fetch the app's pinned source:

   ```bash
   ./scripts/fetch-source.sh --app <slug>
   ```

2. Make the change inside `apps/<slug>/src/` — for a local app, make it in the
   repository as usual.

3. Turn the change into a patch file:

   ```bash
   git -C apps/<slug>/src diff > ../<slug>/patches/001-what-it-does.patch
   ```

   (Use `git add -N` first if the change adds new files, so they appear in the
   diff.)

4. Add the file name to the app's `"patches"` array in `apps/registry.json`.

5. Test it against a clean tree:

   ```bash
   ./scripts/fetch-source.sh --app <slug> --force     # clean source again
   ./scripts/apply-patches.sh --app <slug> --check    # dry run
   ./scripts/apply-patches.sh --app <slug>            # apply for real
   ./scripts/validate.sh
   ```

## Applying

```bash
./scripts/apply-patches.sh --app <slug>          # apply, in order
./scripts/apply-patches.sh --app <slug> --check  # verify only, change nothing
./scripts/apply-patches.sh --app <slug> --reverse
```

The workflow runs `apply-patches.sh` automatically before every build, so you
never apply patches by hand in CI.

## What happens when a patch fails

The run **stops at the first failure**. Nothing after it is attempted, the
script exits non-zero, and the message names the patch. There is no `--force`,
no automatic three-way merge, and no "skipped because it conflicted" — a
silently dropped patch would mean the build no longer contains the change you
reviewed, which is worse than a red build.

A patch normally fails for one of two reasons:

| Cause | Fix |
| --- | --- |
| The pinned upstream commit changed and the code moved | Re-fetch, rebase the patch onto the new source, bump its number |
| Someone edited the patch file by hand | Re-create it from a working tree (`git diff`) |

## Avoiding a double apply

Applied patch names are recorded in `apps/<slug>/patches/.applied` (ignored by
git). Re-running the script skips patches that are already applied, so a build
that retries the same job does not apply `001` twice. `--reverse` removes them
newest-first and updates that record.

## Removing a patch

Reverse it, delete the file, and remove its name from the registry array:

```bash
./scripts/apply-patches.sh --app <slug> --reverse
rm apps/<slug>/patches/002-old-change.patch
# then edit the "patches" array in apps/registry.json
./scripts/validate.sh
```

If a later patch depends on an earlier one, remove them in reverse order.

## Patching vs. forking

A patch is right when the change is small and you want to keep tracking
upstream. If you are replacing most of the app, fork it and point
`source_url` at your fork — patches are for modifications, not for ownership.
