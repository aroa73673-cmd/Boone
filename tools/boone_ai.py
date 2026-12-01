#!/usr/bin/env python3
"""boone_ai - autonomous AI workspace that works offline or with Ollama/OpenAI.

Three providers, in order of preference when nothing is configured:

``local``
    Deterministic, offline. Reads the analyzer report, workspace files, and
    xcodebuild logs directly. Produces grounded explanations, structured log
    diagnostics, and deterministic config/fix proposals without calling an LLM.
``ollama``
    A local/open-source model served by Ollama at ``OLLAMA_HOST`` (default
    ``http://127.0.0.1:11434``).
``openai``
    Any OpenAI-compatible ``/chat/completions`` endpoint, configured with
    ``BOONE_AI_BASE_URL`` and ``BOONE_AI_MODEL`` and authorised with
    ``BOONE_AI_API_KEY``.

Boundaries:
* Never exposes secrets.
* Never runs untrusted uploaded code.
* Never writes outside the authorised project workspace.
* Never applies proposed changes without explicit approval.
"""

from __future__ import annotations

import datetime
import difflib
import json
import os
import re
import urllib.error
import urllib.request
import uuid
from typing import Any, Dict, List, Optional

TOOL_VERSION = "2.0.0"
PROVIDERS = ("local", "ollama", "openai")
PROPOSAL_ID_RE = re.compile(r"^[0-9a-f]{32}$")
MAX_CONTEXT_CHARS = 32_000


class AIError(Exception):
    """A provider or workspace AI action failed."""


def configured_provider(settings: Optional[Dict[str, Any]] = None) -> str:
    settings = settings or {}
    value = str(settings.get("ai_provider") or os.environ.get("BOONE_AI_PROVIDER") or "local")
    return value if value in PROVIDERS else "local"


def _prompt(report: Dict[str, Any], question: str) -> str:
    app = report.get("app", {})
    binaries = report.get("binaries", [])
    summary = {
        "bundle_id": app.get("bundle_id"),
        "version": app.get("version"),
        "minimum_ios": app.get("minimum_version"),
        "binaries": [
            {"path": entry.get("path"), "cpus": entry.get("cpu_names")}
            for entry in binaries
        ],
        "frameworks": [item.get("path") for item in report.get("frameworks", [])],
        "entitlements": [
            key
            for entry in binaries
            for arch in entry.get("architectures", [])
            for key in (arch.get("entitlements") or {}).get("keys", [])
        ],
        "warnings": report.get("warnings", []),
        "conclusions": [item.get("statement") for item in report.get("conclusions", [])],
    }
    return (
        "You are explaining an IPA's observed metadata. Do not claim the source "
        "code was recovered, and do not speculate beyond the facts below.\n"
        "Facts: %s\nQuestion: %s\n" % (json.dumps(summary, sort_keys=True), question)
    )


def _local_answer(report: Dict[str, Any], question: str) -> str:
    app = report.get("app", {})
    binaries = report.get("binaries", [])
    cpus = sorted({cpu for entry in binaries for cpu in entry.get("cpu_names", [])})
    keys = sorted(
        {
            key
            for entry in binaries
            for arch in entry.get("architectures", [])
            for key in (arch.get("entitlements") or {}).get("keys", [])
        }
    )
    frameworks = [item.get("path") for item in report.get("frameworks", [])]
    lines = ["Offline explanation (no model was called):"]
    if app.get("bundle_id"):
        lines.append("- Bundle identifier: %s." % app["bundle_id"])
    if app.get("version"):
        lines.append("- Version %s." % app["version"])
    if cpus:
        lines.append("- Architectures: %s." % ", ".join(cpus))
    if frameworks:
        lines.append("- Embeds %d framework(s)/dylib(s)." % len(frameworks))
    if keys:
        lines.append("- Entitlements: %s." % ", ".join(keys))
    for warning in report.get("warnings", []) or []:
        lines.append("- Warning: %s" % warning)
    lines.append(
        "This is a structured summary of the report. Configure Ollama or an "
        "OpenAI-compatible endpoint in Settings for free-form explanation."
    )
    return "\n".join(lines)


def _post_json(url: str, payload: Dict[str, Any], headers: Dict[str, str], timeout: int = 60) -> Dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json", **headers},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as error:
        raise AIError("provider returned HTTP %s" % error.code) from error
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        raise AIError("provider unreachable: %s" % error) from error


def _ollama_answer(prompt: str, settings: Dict[str, Any]) -> str:
    host = str(settings.get("ollama_host") or os.environ.get("OLLAMA_HOST") or "http://127.0.0.1:11434")
    model = str(settings.get("ollama_model") or settings.get("ai_model") or os.environ.get("BOONE_OLLAMA_MODEL") or "llama3.1")
    payload = _post_json(
        host.rstrip("/") + "/api/generate",
        {"model": model, "prompt": prompt, "stream": False},
        {},
    )
    answer = payload.get("response")
    if not isinstance(answer, str) or not answer.strip():
        raise AIError("ollama returned no text")
    return answer.strip()


def _openai_answer(prompt: str, settings: Dict[str, Any]) -> str:
    key = str(settings.get("api_key") or os.environ.get("BOONE_AI_API_KEY") or "")
    if not key:
        raise AIError("no BOONE_AI_API_KEY configured")
    base = str(
        settings.get("base_url")
        or os.environ.get("BOONE_AI_BASE_URL")
        or "https://api.openai.com/v1"
    )
    model = str(settings.get("model") or settings.get("ai_model") or os.environ.get("BOONE_AI_MODEL") or "gpt-4o-mini")
    payload = _post_json(
        base.rstrip("/") + "/chat/completions",
        {
            "model": model,
            "messages": [{"role": "user", "content": prompt}],
            "temperature": 0.2,
        },
        {"Authorization": "Bearer " + key},
    )
    choices = payload.get("choices") or []
    if not choices:
        raise AIError("provider returned no choices")
    message = choices[0].get("message") or {}
    answer = message.get("content")
    if not isinstance(answer, str) or not answer.strip():
        raise AIError("provider returned no text")
    return answer.strip()


def explain(
    report: Dict[str, Any],
    question: str = "Summarise this app for a developer.",
    settings: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Answer a question about a report. Returns the answer and its provenance."""
    settings = settings or {}
    provider = configured_provider(settings)
    prompt = _prompt(report, question)
    if provider == "local":
        return {
            "provider": "local",
            "model": None,
            "answer": _local_answer(report, question),
            "note": "Deterministic offline explanation. No language model was contacted.",
        }
    if provider == "ollama":
        return {
            "provider": "ollama",
            "model": str(settings.get("ollama_model") or settings.get("ai_model") or os.environ.get("BOONE_OLLAMA_MODEL") or "llama3.1"),
            "answer": _ollama_answer(prompt, settings),
            "note": "Local model via Ollama.",
        }
    return {
        "provider": "openai",
        "model": str(settings.get("model") or settings.get("ai_model") or os.environ.get("BOONE_AI_MODEL") or "gpt-4o-mini"),
        "answer": _openai_answer(prompt, settings),
        "note": "OpenAI-compatible endpoint. The operator supplies the key.",
    }


def status(settings: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    settings = settings or {}
    provider = configured_provider(settings)
    return {
        "provider": provider,
        "providers": list(PROVIDERS),
        "ollama_host": settings.get("ollama_host")
        or os.environ.get("OLLAMA_HOST")
        or "http://127.0.0.1:11434",
        "openai_configured": bool(
            settings.get("api_key") or os.environ.get("BOONE_AI_API_KEY")
        ),
        "local_always_available": True,
    }


# ---------------------------------------------------------------------------
# Autonomous Workspace Inspection, Edit Proposals, and Build Log Diagnostics
# ---------------------------------------------------------------------------


def _build_commands_for(meta: Dict[str, Any]) -> List[str]:
    scheme = meta.get("scheme") or meta.get("name") or "App"
    if meta.get("workspace_path"):
        target = "-workspace %s" % meta["workspace_path"]
    elif meta.get("project_path"):
        target = "-project %s" % meta["project_path"]
    else:
        return []
    return [
        "xcodebuild %s -scheme %s -configuration Release -destination 'generic/platform=iOS' CODE_SIGNING_ALLOWED=NO archive"
        % (target, scheme),
        "xcodebuild test %s -scheme %s -configuration Debug -destination 'platform=iOS Simulator,name=iPhone 16' CODE_SIGNING_ALLOWED=NO"
        % (target, scheme),
    ]


def _collect_project_context(workspace_mgr: Any, project_id: str) -> Dict[str, Any]:
    meta = workspace_mgr.get_project(project_id)
    files = workspace_mgr.list_files(project_id)
    excerpts: List[Dict[str, Any]] = []
    used = 0
    priority = [
        f
        for f in files
        if f.get("editable")
        and (
            f["path"].endswith(".swift")
            or f["path"].endswith("Info.plist")
            or f["path"].endswith("Package.swift")
            or f["path"].endswith("Podfile")
        )
    ]
    for item in priority[:20]:
        if used >= MAX_CONTEXT_CHARS:
            break
        try:
            read = workspace_mgr.read_file(project_id, item["path"])
        except Exception:
            continue
        snippet = read["content"][: min(4000, MAX_CONTEXT_CHARS - used)]
        used += len(snippet)
        excerpts.append({"path": item["path"], "content": snippet})
    return {
        "meta": {
            "project_id": meta["project_id"],
            "name": meta.get("name"),
            "package_kind": meta.get("package_kind"),
            "capabilities": meta.get("capabilities"),
            "bundle_id": meta.get("bundle_id"),
            "display_name": meta.get("display_name"),
            "version": meta.get("version"),
            "build_number": meta.get("build_number"),
            "min_ios": meta.get("min_ios"),
            "project_path": meta.get("project_path"),
            "workspace_path": meta.get("workspace_path"),
            "scheme": meta.get("scheme"),
        },
        "file_count": len(files),
        "files": [f["path"] for f in files[:150]],
        "excerpts": excerpts,
    }


def _extract_json_block(text: str) -> Optional[Dict[str, Any]]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```[a-zA-Z]*\n?", "", cleaned)
        cleaned = re.sub(r"\n?```$", "", cleaned)
    try:
        parsed = json.loads(cleaned)
        return parsed if isinstance(parsed, dict) else None
    except ValueError:
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            return None
        try:
            parsed = json.loads(match.group(0))
            return parsed if isinstance(parsed, dict) else None
        except ValueError:
            return None


def _local_proposals(ctx: Dict[str, Any], goal: str) -> Dict[str, Any]:
    meta = ctx["meta"]
    edits: List[Dict[str, Any]] = []
    notes: List[str] = []

    if not (meta.get("capabilities") or {}).get("source_available"):
        return {
            "summary": "This project (%s) has no editable source code; only IPA metadata/asset inspection and limited patching are possible."
            % meta.get("package_kind"),
            "edits": [],
            "notes": (meta.get("capabilities") or {}).get("limitations") or [],
        }

    # Parse explicit structured instructions in goal for offline deterministic mode
    bundle_match = re.search(
        r"bundle(?:\s*id(?:entifier)?)?\s*(?:to|=|:)\s*([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)",
        goal,
        re.IGNORECASE,
    )
    name_match = re.search(
        r"(?:display\s*name|app\s*name)\s*(?:to|=|:)\s*[\"']?([A-Za-z0-9 _.-]{1,40})[\"']?",
        goal,
        re.IGNORECASE,
    )
    version_match = re.search(
        r"version\s*(?:to|=|:)\s*([0-9]+(?:\.[0-9]+){0,2})",
        goal,
        re.IGNORECASE,
    )
    config_updates: Dict[str, Any] = {}
    if bundle_match:
        config_updates["bundle_id"] = bundle_match.group(1).strip()
    if name_match:
        config_updates["display_name"] = name_match.group(1).strip()
    if version_match:
        config_updates["version"] = version_match.group(1).strip()
    if config_updates:
        edits.append(
            {
                "type": "update_config",
                "config": config_updates,
                "reason": "Update project configuration per user goal.",
            }
        )

    # Check common build pitfalls in excerpts
    min_ios = meta.get("min_ios") or ""
    if min_ios and float(min_ios.split(".")[0]) < 13:
        edits.append(
            {
                "type": "update_config",
                "config": {"min_ios": "15.0"},
                "reason": "Raise deployment target from %s to 15.0 for Xcode 26 compatibility." % min_ios,
            }
        )

    if any(f.endswith("Podfile") for f in ctx["files"]) and not meta.get("workspace_path"):
        notes.append("Podfile detected without an .xcworkspace: run `pod install` on the macOS build worker before archiving.")
    if any(f.endswith("Package.swift") for f in ctx["files"]):
        notes.append("Swift Package manifest detected: `xcodebuild -resolvePackageDependencies` will run during macOS build.")

    swift_count = sum(1 for f in ctx["files"] if f.endswith(".swift"))
    summary = (
        "Inspected %d file(s) (%d Swift) in %s (%s). "
        % (ctx["file_count"], swift_count, meta.get("name"), meta.get("package_kind"))
    )
    if edits:
        summary += "Prepared %d deterministic configuration edit(s) awaiting your approval." % len(edits)
    else:
        summary += "No automated offline edits inferred for this goal; use the file editor or configure Ollama/OpenAI for free-form code generation."
    return {"summary": summary, "edits": edits, "notes": notes}


def inspect_and_propose(
    workspace_mgr: Any,
    project_id: str,
    goal: str,
    settings: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Inspect a workspace project and produce an approval-gated change proposal."""
    settings = settings or {}
    ctx = _collect_project_context(workspace_mgr, project_id)
    meta = ctx["meta"]
    provider = configured_provider(settings)
    build_commands = _build_commands_for(meta)

    if provider == "local":
        plan = _local_proposals(ctx, goal)
        model_used = None
        note = "Deterministic offline inspection. No language model was contacted."
    else:
        prompt = (
            "You are Boone AI Workspace, a senior iOS engineer. Inspect the project below and "
            "propose safe, minimal edits for the user's goal.\n"
            "Rules:\n"
            "- Never invent files outside the workspace.\n"
            "- Return ONLY valid JSON with keys: summary (string), notes (list of strings), "
            "edits (list of objects with type='write_file' and path/content/reason, OR type='update_config' and config/reason).\n"
            "Project: %s\nGoal: %s\n"
            % (json.dumps(ctx, ensure_ascii=False), goal[:2000])
        )
        raw = (
            _ollama_answer(prompt, settings)
            if provider == "ollama"
            else _openai_answer(prompt, settings)
        )
        parsed = _extract_json_block(raw)
        if not parsed:
            plan = {"summary": raw[:2000], "edits": [], "notes": ["Model did not emit structured JSON edits."]}
        else:
            plan = {
                "summary": str(parsed.get("summary") or "Proposed edits ready for review."),
                "edits": list(parsed.get("edits") or []),
                "notes": [str(n) for n in (parsed.get("notes") or [])],
            }
        model_used = str(settings.get("ai_model") or settings.get("model") or settings.get("ollama_model") or "")
        note = "Generated by %s; requires explicit user approval before applying." % provider

    # Validate and enrich edits with unified diffs
    validated_edits: List[Dict[str, Any]] = []
    for edit in plan.get("edits") or []:
        if not isinstance(edit, dict):
            continue
        etype = edit.get("type")
        if etype == "write_file" and isinstance(edit.get("path"), str) and isinstance(edit.get("content"), str):
            rel = edit["path"].replace("\\", "/").lstrip("/")
            if ".." in rel.split("/"):
                continue
            before = ""
            try:
                before = workspace_mgr.read_file(project_id, rel)["content"]
            except Exception:
                pass
            diff_lines = list(
                difflib.unified_diff(
                    before.splitlines(),
                    edit["content"].splitlines(),
                    fromfile="a/" + rel,
                    tofile="b/" + rel,
                    lineterm="",
                )
            )
            validated_edits.append(
                {
                    "type": "write_file",
                    "path": rel,
                    "content": edit["content"],
                    "reason": str(edit.get("reason") or "AI proposed edit"),
                    "diff_preview": "\n".join(diff_lines[:80]),
                }
            )
        elif etype == "update_config" and isinstance(edit.get("config"), dict):
            validated_edits.append(
                {
                    "type": "update_config",
                    "config": edit["config"],
                    "reason": str(edit.get("reason") or "Update project configuration"),
                    "diff_preview": json.dumps(edit["config"], indent=2),
                }
            )

    proposal_id = uuid.uuid4().hex
    proposal = {
        "proposal_id": proposal_id,
        "project_id": project_id,
        "goal": goal,
        "provider": provider,
        "model": model_used,
        "note": note,
        "summary": plan.get("summary", ""),
        "notes": plan.get("notes", []),
        "edits": validated_edits,
        "build_commands": build_commands,
        "requires_approval": True,
        "applied": False,
        "created_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
    }
    pdir = os.path.join(workspace_mgr._project_dir(project_id), "proposals")
    os.makedirs(pdir, mode=0o700, exist_ok=True)
    with open(os.path.join(pdir, proposal_id + ".json"), "w", encoding="utf-8") as handle:
        json.dump(proposal, handle, indent=2)
    os.chmod(os.path.join(pdir, proposal_id + ".json"), 0o600)
    return proposal


def apply_proposal(
    workspace_mgr: Any,
    project_id: str,
    proposal_id: str,
    approved: bool = False,
) -> Dict[str, Any]:
    """Apply an explicitly approved AI edit proposal inside the project workspace."""
    if not approved:
        raise AIError("explicit user approval (approved=true) is required before applying AI edits")
    if not PROPOSAL_ID_RE.fullmatch(proposal_id or ""):
        raise AIError("invalid proposal id")
    ppath = os.path.join(workspace_mgr._project_dir(project_id), "proposals", proposal_id + ".json")
    if not os.path.isfile(ppath):
        raise AIError("proposal %s not found" % proposal_id)
    with open(ppath, "r", encoding="utf-8") as handle:
        proposal = json.load(handle)
    if proposal.get("applied"):
        raise AIError("proposal %s has already been applied" % proposal_id)
    edits = proposal.get("edits") or []
    if not edits:
        raise AIError("proposal %s contains no edits to apply" % proposal_id)

    snapshot = workspace_mgr.create_snapshot(
        project_id, label="before AI proposal %s" % proposal_id[:8], actor="ai-workspace"
    )
    applied_items: List[Dict[str, Any]] = []
    for edit in edits:
        if edit.get("type") == "write_file":
            res = workspace_mgr.write_file(
                project_id,
                edit["path"],
                edit["content"],
                actor="ai-workspace",
                reason=edit.get("reason", ""),
                auto_snapshot=False,
            )
            applied_items.append({"type": "write_file", "path": res["path"], "size_bytes": res["size_bytes"]})
        elif edit.get("type") == "update_config":
            cfg = edit.get("config") or {}
            workspace_mgr.update_config(
                project_id,
                display_name=cfg.get("display_name"),
                bundle_id=cfg.get("bundle_id"),
                version=cfg.get("version"),
                build_number=cfg.get("build_number"),
                min_ios=cfg.get("min_ios"),
                build_settings=cfg.get("build_settings"),
                actor="ai-workspace",
            )
            applied_items.append({"type": "update_config", "config": cfg})

    proposal["applied"] = True
    proposal["applied_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    proposal["snapshot_id"] = snapshot["snapshot_id"]
    with open(ppath, "w", encoding="utf-8") as handle:
        json.dump(proposal, handle, indent=2)

    return {
        "proposal_id": proposal_id,
        "applied": True,
        "snapshot_id": snapshot["snapshot_id"],
        "applied_edits": applied_items,
        "summary": "Applied %d edit(s) with pre-edit snapshot %s." % (len(applied_items), snapshot["snapshot_id"]),
    }


def diagnose_build_log(
    log_text: str,
    project_meta: Optional[Dict[str, Any]] = None,
    settings: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Parse real xcodebuild logs and diagnose errors/missing dependencies."""
    settings = settings or {}
    lines = (log_text or "").splitlines()
    errors: List[str] = []
    warnings: List[str] = []
    causes: List[str] = []
    fixes: List[str] = []

    for line in lines:
        low = line.lower()
        if ": error:" in low or "error (" in low or "** archive failed **" in low or "** build failed **" in low:
            if line.strip() not in errors:
                errors.append(line.strip())
        elif ": warning:" in low and len(warnings) < 25:
            if line.strip() not in warnings:
                warnings.append(line.strip())

    joined = "\n".join(errors or lines[-120:]).lower()
    if "no such module" in joined:
        causes.append("Missing Swift module / dependency not resolved.")
        fixes.append("Ensure Swift Package dependencies or CocoaPods (`pod install`) are resolved in the build step.")
    if "provisioning profile" in joined or "code signing" in joined or "requires a development team" in joined:
        causes.append("Code signing configuration or provisioning profile mismatch.")
        fixes.append("Use unsigned archive mode (`CODE_SIGNING_ALLOWED=NO`) or verify Team ID, bundle ID, and provisioning profile match.")
    if "iphoneos_deployment_target" in joined or "is only available in ios" in joined:
        causes.append("Deployment target mismatch between source APIs and IPHONEOS_DEPLOYMENT_TARGET.")
        fixes.append("Raise IPHONEOS_DEPLOYMENT_TARGET in Project Config (e.g. to 17.0).")
    if "unable to find a destination" in joined:
        causes.append("Requested simulator or device destination is unavailable on the runner.")
        fixes.append("Use `generic/platform=iOS` for archives or select an installed iOS Simulator UDID.")
    if "xcode" in joined and ("not found" in joined or "does not exist" in joined):
        causes.append("Selected Xcode version is unavailable on the macOS runner.")
        fixes.append("Run `scripts/select-xcode.sh 26` to pick the newest installed Xcode 26.x.")

    if not errors and "** archive succeeded **" not in (log_text or "").lower() and "** build succeeded **" not in (log_text or "").lower():
        if lines:
            causes.append("Build did not report completion; inspect tail of build log.")

    provider = configured_provider(settings)
    llm_note = None
    if provider in ("ollama", "openai") and (errors or lines):
        snippet = "\n".join((errors[:20] or lines[-80:]))[:6000]
        prompt = (
            "Diagnose these real Xcode build errors concisely and list exact fixes.\n"
            "Project: %s\nErrors:\n%s\n"
            % (json.dumps(project_meta or {}), snippet)
        )
        llm_note = (
            _ollama_answer(prompt, settings)
            if provider == "ollama"
            else _openai_answer(prompt, settings)
        )

    return {
        "provider": provider,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors[:30],
        "warnings": warnings[:15],
        "root_causes": causes or (["No build errors found in log."] if not errors else ["See compiler error lines above."]),
        "suggested_fixes": fixes,
        "ai_analysis": llm_note,
    }
