# Boone Control Centre

A mobile-first web interface plus a small standard-library server. It is the
only place the twelve requested sections exist, and every control on it maps to
a real HTTP route.

```sh
export BOONE_CONTROL_TOKEN="$(python3 -c 'import secrets;print(secrets.token_urlsafe(24))')"
python3 tools/boone_control_centre.py --port 8787
# open http://<host>:8787 and paste the token in Settings
```

There is no build step: `web/index.html`, `web/app.js` and `web/styles.css` are
plain files served by the same process.

## Sections and the route behind each

| Section | Route | Real action |
| --- | --- | --- |
| Dashboard | `GET /api/health`, `GET /api/stats`, `POST /api/sweep` | live version, storage usage, delete expired uploads |
| IPA / Project Upload | `POST /api/uploads`, `PUT /api/uploads/{id}`, `PUT …/chunks/{n}`, `POST …/finalize` | allocates a slot, streams or chunks the body, verifies SHA-256 |
| IPA Analyzer | `POST /api/uploads/{id}/analyze` | runs the analyzer, stores the report |
| Application Metadata | (report) | renders `report.app` |
| Binary Inspector | (report) | renders `report.binaries` and architectures |
| Entitlements & Provisioning | (report) | renders keys and profile facts |
| Editable Workspace | `/api/workspace/projects…` | import upload, edit files/config/assets, snapshots, IPA patch |
| AI Assistant | `/api/ai/propose`, `/api/ai/apply`, `/api/ai/diagnose` | inspect, propose, apply approved edits, diagnose logs |
| Reconstruction Workspace | `POST /api/reconstruct` | generates a project from the report |
| SwiftUI Project Generator | `POST /api/reconstruct` | generates from a user spec |
| Cloud Xcode Build | `POST /api/builds` | dispatches `ios-build.yml` / `workspace-build.yml` or queues `macos_worker` |
| Build Logs | `GET /api/builds/{id}/logs` | real job logs |
| Artifact Downloads | `GET /api/builds/{id}/artifacts/{name}` | streams verified IPA/provenance from private storage |
| Settings / Signing | `GET/POST /api/settings`, `GET /api/signing` | provider/retention + signing readiness |

If GitHub is not configured, `/api/builds` returns `github_configured: false`
and the UI says so. It does not show a fake run. Registry builds that need
GitHub return HTTP 503 instead of inventing success.

The iPhone SwiftUI app talks to the same routes through `BooneAPIClient` /
`ChunkedUploadService` / `BuildService` / `WorkspaceService`.

## Upload flow

1. `POST /api/uploads` with `{filename, size, ttl_hours, chunk_size?, expected_sha256?}`
   returns a random 128-bit `upload_id`. The ID is generated server-side; a
   client cannot choose it.
2. **Small / single-stream:** `PUT` the raw bytes with `X-Expected-SHA256`.
3. **Large / resumable (iPhone default):** `PUT` each chunk to
   `/api/uploads/{id}/chunks/{n}` with `X-Chunk-SHA256`, then
   `POST /api/uploads/{id}/finalize` with the whole-file digest. Interrupted
   transfers resume by reading `received_chunks` and skipping completed indexes.
4. The server streams with a byte cap, hashes while writing, `fsync`s, and
   atomically publishes. A mismatch deletes the partial publish target and
   returns `400`. Incomplete uploads never report `verified: true`.
5. `POST /api/uploads/{id}/analyze` runs the analyzer on the stored blob only
   after it is complete.

## Security

* **Private by construction.** Blobs live in `BOONE_DATA_DIR` (default
  `.boone-data/`, git-ignored) with `0o600`; nothing is served from a static
  path. The only way out is an authenticated API call.
* **Expiry.** Each upload carries an expiry. Expired records are refused on
  read and removed by `POST /api/sweep`.
* **Auth.** When `BOONE_CONTROL_TOKEN` is set, every `/api` route except
  `/api/health` requires `Authorization: Bearer …`, compared in constant time.
  The token is stored in the browser's `localStorage` only — never in the repo.
  A successful bearer request also sets an `HttpOnly`, `SameSite=Strict` session
  cookie (`Path=/api`). It exists because a report or project download opened
  with `window.open()` cannot send an `Authorization` header; only `GET`/`HEAD`
  accept the cookie, so it can never authorise a mutation.
* **Headers.** `X-Content-Type-Options: nosniff`, `Referrer-Policy:
  no-referrer`, `Cache-Control: no-store`, and a CSP that allows only same-origin
  scripts and styles.
* **No secrets in logs.** The server logs only 4xx lines, and never headers or
  bodies.

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `BOONE_HOST` | `127.0.0.1` | bind address |
| `BOONE_PORT` | `8787` | port |
| `BOONE_DATA_DIR` | `.boone-data` | private uploads/reports/projects |
| `BOONE_CONTROL_TOKEN` | unset | bearer token; strongly recommended |
| `BOONE_MAX_BYTES` | `2147483648` | per-upload limit (2 GiB default) |
| `BOONE_MAX_TOTAL_BYTES` | `0` | optional total quota across uploads (`0` = unlimited) |
| `BOONE_MIN_FREE_BYTES` | `134217728` | refuse new uploads when free disk would fall below this |
| `BOONE_TTL_HOURS` | `24` | upload lifetime |
| `BOONE_WORKER_TOKEN` | unset | bearer for macOS worker claim/bundle/artifact routes |
| `BOONE_PUBLIC_URL` | unset | public base URL for direct_url workspace transport |
| `BOONE_TRANSFER_SECRET` | unset | encrypts draft-release workspace bundles |
| `GITHUB_TOKEN` | unset | enables build dispatch and run listing (server-side only) |
| `GITHUB_REPOSITORY` | unset | `owner/repo` |
| `BOONE_AI_PROVIDER` | `local` | `local`, `ollama` or `openai` |

Exposing this server beyond your own network is a deliberate decision: do it
behind TLS and a private network (Tailscale, a tunnel with access control). The
built-in server is not hardened for the open internet.

## Tests

`tests/test_control_centre.py` starts the real server on an ephemeral port and
drives health → create → upload (with digest) → analyze → JSON report → HTML
report → reconstruct → zip download → AI explain → delete, plus a 401 without
the token, a 400 on digest mismatch, a 413/400 on oversize, a 422 for a
traversal archive, a 400 for a truncated body, and the cookie-based browser
download path. It never leaks a path or listens on a public interface.
