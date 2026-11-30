#!/usr/bin/env python3
"""Resolve an app slug from apps/registry.json into GitHub Actions outputs."""
import json
import os
import sys

slug = sys.argv[1] if len(sys.argv) > 1 else "boone"
with open("apps/registry.json", encoding="utf-8") as handle:
    registry = json.load(handle)

app = next((item for item in registry["apps"] if item["slug"] == slug), None)
if app is None:
    print("::error::App '" + slug + "' is not in apps/registry.json.")
    raise SystemExit(1)
if not app.get("project") or not app.get("scheme"):
    print("::error::App '" + slug + "' has no project/scheme yet.")
    raise SystemExit(1)

values = [
    ("app_slug", slug),
    ("project", app["project"]),
    ("scheme", app["scheme"]),
    ("bundle_id", app.get("bundle_id", "")),
    ("source_mode", app.get("source_mode", "local")),
]
with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
    for key, value in values:
        out.write(key + "=" + str(value) + "\n")
print("App: " + str(app["name"]) + " - project " + app["project"] + ", scheme " + app["scheme"])
