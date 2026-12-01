# Deploying Boone Control Centre

This directory contains reverse-proxy and systemd templates for running the
Boone backend on a Linux server. Xcode builds still run on macOS (GitHub Actions
or a standalone Mac worker).

## Components

| File | Purpose |
| --- | --- |
| `boone.service` | systemd unit for `tools/boone_control_centre.py` |
| `nginx-boone.conf` | Nginx reverse proxy with 2.5 GiB body limit, buffering off, 600s timeouts |
| `Caddyfile` | Caddy equivalent with streaming and 2560MB request body limit |

## Required environment (`/etc/boone/boone.env`)

```
BOONE_HOST=127.0.0.1
BOONE_PORT=8787
BOONE_DATA_DIR=/var/lib/boone
BOONE_CONTROL_TOKEN=<long random bearer token for iPhone/web>
BOONE_WORKER_TOKEN=<token for macOS worker routes>
BOONE_MAX_BYTES=2147483648
BOONE_MAX_TOTAL_BYTES=0
BOONE_MIN_FREE_BYTES=134217728
BOONE_TTL_HOURS=24
BOONE_PUBLIC_URL=https://boone.example.com
GITHUB_TOKEN=<server-side fine-grained or classic PAT with actions/contents scope>
GITHUB_REPOSITORY=aroa73673-cmd/Boone
BOONE_TRANSFER_SECRET=<optional AES passphrase for draft-release workspace bundles>
BOONE_AI_PROVIDER=local
```

Never put `GITHUB_TOKEN` in the iOS app. The iPhone only stores
`BOONE_CONTROL_TOKEN` in the Keychain.

## Large upload proxy requirements

Chunked uploads use 8 MiB chunks by default (up to 64 MiB). The proxy must:

* allow bodies ≥ configured `BOONE_MAX_BYTES` (default 2 GiB)
* disable request buffering (`proxy_request_buffering off` / Caddy `flush_interval -1`)
* keep send/read timeouts ≥ 600 seconds
* forward `Authorization`, `X-Chunk-SHA256`, and `X-Expected-SHA256`

## macOS worker

On a Mac with Xcode installed:

```bash
export BOONE_SERVER_URL=https://boone.example.com
export BOONE_WORKER_TOKEN=...
python3 tools/boone_macos_worker.py --name "$(scutil --get ComputerName)"
```

The worker claims `macos_worker` jobs, downloads the workspace bundle, runs
`scripts/build-workspace.sh`, and uploads the verified IPA.

## GitHub Actions secrets (signed builds / workspace transport)

| Secret | Required for |
| --- | --- |
| `CERT_P12_BASE64` | signed IPA |
| `CERT_PASSWORD` | signed IPA |
| `PROVISIONING_PROFILE_BASE64` | signed IPA |
| `TEAM_ID` | signed IPA |
| `BUNDLE_ID` | signed IPA |
| `PROFILE_NAME` | optional signed IPA |
| `BOONE_TRANSFER_SECRET` | encrypted draft-release workspace bundles |
| `BOONE_WORKER_TOKEN` | direct_url bundle download from Control Centre |

## Health check

```bash
curl -fsS "$BOONE_PUBLIC_URL/api/health"
curl -fsS -H "Authorization: Bearer $BOONE_CONTROL_TOKEN" "$BOONE_PUBLIC_URL/api/stats"
```
