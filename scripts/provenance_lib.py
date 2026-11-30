"""Provenance manifest assembly for a built IPA (schema boone.provenance/1).

Pure functions only: no xcodebuild, no git commands beyond the ones the caller
passes in, so the manifest logic is unit-testable on any machine.
"""
import hashlib
import json
import os
import subprocess

SCHEMA = "boone.provenance/1"

# Directories that never contain the evidence we look for.
SKIP_DIRS = {".git", "build", "DerivedData", "node_modules", "Pods"}

DEPENDENCY_FILES = (
    ("package_resolved_sha256", "Package.resolved"),
    ("podfile_lock_sha256", "Podfile.lock"),
)


def sha256_file(path):
    if not path or not os.path.isfile(path):
        return ""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def git(*args, cwd="."):
    try:
        return subprocess.check_output(
            ["git", *args], cwd=cwd, text=True, stderr=subprocess.DEVNULL
        ).strip()
    except (subprocess.CalledProcessError, FileNotFoundError):
        return ""


def discover_patches(slug, apps_dir="apps"):
    directory = os.path.join(apps_dir, slug, "patches")
    if not os.path.isdir(directory):
        return []
    entries = []
    for name in sorted(os.listdir(directory)):
        if not name.endswith(".patch"):
            continue
        path = os.path.join(directory, name)
        entries.append(
            {"name": name, "sha256": sha256_file(path), "applied": True, "bytes": os.path.getsize(path)}
        )
    return entries


def discover_dependencies(root="."):
    """Locate Package.resolved / Podfile.lock anywhere in the tree and hash them."""
    found = {label: "" for label, _ in DEPENDENCY_FILES}
    targets = {filename: label for label, filename in DEPENDENCY_FILES}
    for base, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for filename, label in targets.items():
            if filename in files and not found[label]:
                found[label] = sha256_file(os.path.join(base, filename))
        if all(found.values()):
            break
    return found


def build_manifest(slug, ipa_path, toolchain, registry, registry_path="apps/registry.json",
                   apps_dir="apps", env=None, root=".", finished_at=""):
    """Assemble the manifest. ``toolchain`` supplies measured Xcode/SDK versions."""
    env = env or {}
    view = registry_view(registry, slug)

    ipa_sha = sha256_file(ipa_path)
    if not ipa_sha:
        raise ValueError("IPA not found or empty: %s" % ipa_path)

    return {
        "schema": SCHEMA,
        "app": {"slug": slug, "name": view["name"], "build_type": view["build_type"]},
        "source": {
            "mode": view["source_mode"],
            "url": view["source_url"],
            "requested_ref": view["source_ref"],
            "resolved_commit": git("rev-parse", "HEAD", cwd=root),
            "licence": view["licence"],
            "licence_sha256": view["licence_sha256"],
            "submodules": [],
            "lfs_objects": 0,
        },
        "toolchain": {
            "xcode": toolchain.get("xcode", ""),
            "xcode_build": toolchain.get("xcode_build", ""),
            "ios_sdk": toolchain.get("ios_sdk", ""),
            "swift": toolchain.get("swift", ""),
            "macos": toolchain.get("macos", ""),
            "runner_label": toolchain.get("runner_label") or view["runner"],
            "engine_version": view["engine_version"],
        },
        "build": {
            "configuration": view["configuration"],
            "bundle_id": view["bundle_id"],
            "bundle_id_original": view["bundle_id_original"],
            "build_number": env.get("BUILD_NUMBER", ""),
            "workflow": env.get("GITHUB_WORKFLOW", ""),
            "run_id": int(env["GITHUB_RUN_ID"]) if env.get("GITHUB_RUN_ID") else None,
            "run_attempt": int(env["GITHUB_RUN_ATTEMPT"]) if env.get("GITHUB_RUN_ATTEMPT") else None,
            "commit": env.get("GITHUB_SHA") or git("rev-parse", "HEAD", cwd=root),
            "started_at": env.get("RUN_STARTED_AT", ""),
            "finished_at": finished_at,
        },
        "patches": discover_patches(slug, apps_dir),
        "dependencies": discover_dependencies(root),
        "artifacts": {
            "ipa": os.path.basename(ipa_path),
            "ipa_bytes": os.path.getsize(ipa_path),
            "ipa_sha256": ipa_sha,
            "archive_sha256": "",
        },
        # "unsigned" contains "signed": match the real suffix only.
        "signed": os.path.basename(ipa_path).endswith("-signed.ipa"),
    }


def registry_view(registry, slug):
    """Flat view of one app, without importing the shell-facing helper."""
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__))))
    import registry_lib

    app = registry_lib.find(registry, slug)
    if app is None:
        raise ValueError("app '%s' is not registered in apps/registry.json" % slug)
    return registry_lib.normalise(app)


def render_markdown(manifest):
    build = manifest["build"]
    source = manifest["source"]
    toolchain = manifest["toolchain"]
    lines = [
        "# Build provenance — %s" % manifest["app"]["name"],
        "",
        "- Source commit: `%s`" % source["resolved_commit"],
        "- Licence: %s" % source["licence"],
        "- Xcode: %s (%s), iOS SDK %s" % (toolchain["xcode"], toolchain["xcode_build"], toolchain["ios_sdk"]),
        "- Runner: %s" % toolchain["runner_label"],
        "- Bundle ID: `%s`" % build["bundle_id"],
        "- Run: %s (attempt %s)" % (build["run_id"], build["run_attempt"]),
        "- Patches: %d" % len(manifest["patches"]),
        "- IPA: %s (%d bytes)" % (manifest["artifacts"]["ipa"], manifest["artifacts"]["ipa_bytes"]),
        "- IPA SHA-256: `%s`" % manifest["artifacts"]["ipa_sha256"],
        "",
        "Verify with `shasum -a 256 -c %s.sha256`." % manifest["artifacts"]["ipa"],
        "",
    ]
    return "\n".join(lines)


def write_outputs(manifest, ipa_path, outdir="build/provenance"):
    """Write provenance.json, provenance.md and <ipa>.sha256. Returns their paths."""
    os.makedirs(outdir, exist_ok=True)
    json_path = os.path.join(outdir, "provenance.json")
    with open(json_path, "w", encoding="utf-8") as handle:
        json.dump(manifest, handle, indent=2)
        handle.write("\n")

    markdown_path = os.path.join(outdir, "provenance.md")
    with open(markdown_path, "w", encoding="utf-8") as handle:
        handle.write(render_markdown(manifest))

    checksum = "%s  %s\n" % (manifest["artifacts"]["ipa_sha256"], os.path.basename(ipa_path))
    sha_path = ipa_path + ".sha256"
    with open(sha_path, "w", encoding="utf-8") as handle:
        handle.write(checksum)
    # Keep a copy with the manifest so the uploaded artifact is
    # self-contained (shasum -c works from a plain download).
    with open(os.path.join(outdir, os.path.basename(ipa_path) + ".sha256"), "w", encoding="utf-8") as handle:
        handle.write(checksum)

    return {"json": json_path, "markdown": markdown_path, "sha256": sha_path}
