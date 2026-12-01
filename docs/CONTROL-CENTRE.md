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
| IPA Upload | `POST /api/uploads`, `PUT /api/uploads/{id}` | allocates a slot, streams the body, verifies SHA-256 |
| IPA Analyzer | `POST /api/uploads/{id}/analyze` | runs the analyzer, stores the report |
| Application Metadata | (report) | renders `report.app` |
| Binary Inspector | (report) | renders `report.binaries` and architectures |
| Entitlements & Provisioning | (report) | renders keys and profile facts |
| Reconstruction Workspace | `POST /api/reconstruct` | generates a project from the report |
| SwiftUI Project Generator | `POST /api/reconstruct` | generates from a user spec |
| Cloud Xcode Build | `POST /api/builds` | dispatches `ios-build.yml` through the GitHub API |
| Build Logs | `GET /api/builds` | lists real runs and conclusions |
| Artifact Downloads | (runs) | links the run's artifact download URLs |
| Settings | `GET/POST /api/settings` | persists provider and retention choices |

If GitHub is not configured, `/api/builds` returns `github_configured: false`
and the UI says so. It does not show a fake run.

## Upload flow

1. `POST /api/uploads` with `{filename, size, ttl_hours}` returns a random
   128-bit `upload_id` and a one-shot URL. The ID is generated server-side; a
   client cannot choose it.
2. The browser `PUT`s the raw bytes to that URL with `X-Expected-SHA256`.
   Progress comes from `XMLHttpRequest.upload.onprogress`.
3. The server streams to a `.part` file with a byte cap, hashes while writing,
   compares the digest, `fsync`s and atomically renames. A mismatch deletes the
   partial file and returns `400`.
4. `POST /api/uploads/{id}/analyze` runs the analyzer on the stored blob only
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
| `BOONE_MAX_BYTES` | `524288000` | per-upload limit (500 MiB) |
| `BOONE_TTL_HOURS` | `24` | upload lifetime |
| `GITHUB_TOKEN` | unset | enables build dispatch and run listing |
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
