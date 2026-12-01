# AI workspace

`tools/boone_ai.py` explains an analyzer report. It is deliberately boring about
providers: the default works offline, with no account, no key and no network.

| Provider | Cost | Requires | When it is used |
| --- | --- | --- | --- |
| `local` | free | nothing | default |
| `ollama` | free (your hardware) | a local Ollama server | selected explicitly |
| `openai` | billed by that provider | an operator-supplied key | selected explicitly |

Nothing is contacted unless the operator selects that provider. There is no
default remote endpoint and no telemetry.

```sh
python3 - <<'PY'
import json, sys
sys.path.insert(0, "tools")
import boone_ai, boone_analyzer
report = boone_analyzer.analyze_ipa("App.ipa")
print(boone_ai.explain(report, "What does this app request?")["answer"])
PY
```

## The offline provider

It does not pretend to be a language model. It walks the report and emits a
deterministic summary — bundle id, version, architectures, framework count,
entitlement keys, warnings — then states plainly that no model was called and
points at Settings for a real one. That makes the feature useful on day one and
impossible to mistake for a hallucination.

## Ollama

```sh
ollama serve
ollama pull llama3.1
export BOONE_AI_PROVIDER=ollama
export BOONE_OLLAMA_MODEL=llama3.1
export OLLAMA_HOST=http://127.0.0.1:11434
```

## OpenAI-compatible endpoints

Any server implementing `POST /chat/completions` works, including
self-hosted gateways:

```sh
export BOONE_AI_PROVIDER=openai
export BOONE_AI_BASE_URL=https://your-endpoint/v1
export BOONE_AI_MODEL=your-model
export BOONE_AI_API_KEY=...      # set in the environment, never in the repo
```

The Control Centre's Settings panel switches providers and stores only
non-secret values; the key stays in the process environment.

## Prompt contract

The prompt hands the model structured facts and instructs it not to claim the
source was recovered and not to speculate beyond those facts. It does not send
the IPA. If a provider fails, the API returns `502` with the reason and the UI
shows it — there is no cached or invented answer.

## Authorised tooling

The workspace is an explanation layer over the analyzer's output. It does not
bundle Ghidra, Frida, Malimite or ReIPA, and it will not download or run an
unverified binary. Those tools remain separate, licensed on their own terms,
and are best used on a machine you control against software you are authorised
to analyse. Connecting them would mean an adapter that shells out to a locally
installed copy and feeds its output back as an observation — the report schema
already separates observations from conclusions, so that is additive rather
than a rewrite.

`tests/test_ai.py` covers provider selection, the offline answer, a missing key
failing loudly, and a transport error being reported rather than swallowed.
