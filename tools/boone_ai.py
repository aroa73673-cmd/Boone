#!/usr/bin/env python3
"""boone_ai - a configurable AI workspace that works without a paid API.

Three providers, in order of preference when nothing is configured:

``local``
    Deterministic, offline. It does not call a language model. It reads the
    analyzer report and answers from structured facts, and it says so. This is
    the default so the feature is useful with zero accounts and zero cost.
``ollama``
    A local/open-source model served by Ollama at ``OLLAMA_HOST`` (default
    ``http://127.0.0.1:11434``). No API key, no vendor account.
``openai``
    Any OpenAI-compatible ``/chat/completions`` endpoint, configured with
    ``BOONE_AI_BASE_URL`` and ``BOONE_AI_MODEL`` and authorised with
    ``BOONE_AI_API_KEY``. Never enabled implicitly: it is only used when the
    operator selects it.

No provider is contacted unless it was explicitly selected. There is no
telemetry and no default remote endpoint.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional

TOOL_VERSION = "1.0.0"
PROVIDERS = ("local", "ollama", "openai")


class AIError(Exception):
    """A provider could not answer."""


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
    model = str(settings.get("ollama_model") or os.environ.get("BOONE_OLLAMA_MODEL") or "llama3.1")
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
    model = str(settings.get("model") or os.environ.get("BOONE_AI_MODEL") or "gpt-4o-mini")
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
            "model": str(settings.get("ollama_model") or os.environ.get("BOONE_OLLAMA_MODEL") or "llama3.1"),
            "answer": _ollama_answer(prompt, settings),
            "note": "Local model via Ollama.",
        }
    return {
        "provider": "openai",
        "model": str(settings.get("model") or os.environ.get("BOONE_AI_MODEL") or "gpt-4o-mini"),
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
