# Optional Modal cloud backend (operator setup)

This is a deployment adapter for the existing private Video2Context API, not a second frontend. Once deployed, both the Modal HTTPS web endpoint and a separately hosted reverse proxy can serve the same interface. The browser sends the video URL, and the Modal CPU worker obtains media, runs speech recognition/OCR and writes exports. The user does **not** run a terminal or process the video on their device.

## Before deploying: no unexpected charges

- A Modal account/workspace and authorized deployment credentials are required. No account is created, no credit card is entered, and no service is purchased by this adapter.
- Check the current [pricing](https://modal.com/pricing) in the actual workspace. The Starter plan advertises $30/month of included compute credits; additional usage may be billable. Credits and quota eligibility are account-dependent, not a promise of unlimited free processing.
- Set and verify a hard workspace [spending limit](https://modal.com/docs/guide/billing) **before** deploying. To stay within the included allocation, constrain total compute usage to the included credits and/or set a hard net spend limit of zero if the account supports that. Do not deploy if a genuine no-overage budget cannot be verified. No paid add-ons or GPU are configured here.
- `max_containers=1` per function; one active processing container, up to 5 queued/running jobs, 45-minute processing deadline per job. This is rate control, not a spending cap. The storage and web endpoints can consume credits independently. Check usage and stop the app before the budget is exhausted. No minimum warm containers are configured.

## Provisioning (for a project operator or deployment CI, not a Video2Context user)

1. Install the Modal Python SDK from `deploy/requirements-modal.txt` in the deployment environment and obtain operator authorization. See [getting started](https://modal.com/docs/guide).
2. In the Modal dashboard create a secret named `v2c-web` (never commit secrets), with these fields:
   - `V2C_PASSWORD`: privately generated strong random password, at least 16 characters, share only with the intended user.
   - `V2C_SESSION_SECRET`: independently generated cryptographic random string, at least 32 characters. Keep stable across restarts or existing sessions are invalidated.
   - `V2C_PUBLIC_ORIGIN`: exact HTTPS origin of the deployed Modal web endpoint, no path or trailing slash (usually `https://<workspace>--video2context-cloud-web.modal.run`; verify the actual address in Modal). This is the backend origin even when a separate frontend reverse-proxies it.
   - `V2C_DAILY_MICRO` and `V2C_MONTHLY_MICRO`: positive integer admission budgets in micro-units (1 USD = 1,000,000).
   - `V2C_MICRO_PER_SECOND`: positive integer worker price per second in the same unit. Missing budget or price settings block admission with `budget_not_configured` or `price_unknown`. The Modal secret must contain all three keys.
3. From an authorized operator CI environment or the repository root, deploy `modal deploy modal_app.py`. The named Dict `v2c-jobs` and Volume `v2c-data` are created if absent. Do not expose deployment tokens in the frontend. Set Modal API token ID and secret through the operator's CI secret manager when automating a deployment; avoid console echo and committing credential files.
4. Open the reported HTTPS URL; verify `/api/session`, sign in, submit one public supported link and a small SRT test, check progress, result, exports, cancellation, and billing. For a separate frontend, configure its server-side reverse proxy to target the exact HTTPS backend origin, set upstream Host and Origin appropriately, forward the `v2c_session` cookie and `X-V2C` header, and keep the backend credentials out of client code. Verify HTTPS cookie forwarding; never broadly enable CORS.
5. After deploy, the normal user only opens the website and pastes a link. No PowerShell or local server is required. The actual account, credentials, hard budget and end-to-end live media smoke test are prerequisites; this repository does not establish them merely by including the deployment file.

## Processing and failure behavior

- The HTTP handler uses `Function.spawn` and returns a job ID; the client polls the existing `/api/jobs` API. A long analysis does not occupy a browser connection or the Modal webhook timeout. Dict holds metadata, cancellation flags and provider call IDs; Volume holds uploads, actual results and media. Explicit commit precedes publication of successful job status, and readers reload the Volume before accessing state. The original process-isolated media pipeline handles download/transcription/OCR; the adapter never invents results.
- Result reuse applies to matching source/options via the web API. The same request ID also cannot create duplicate work while its job remains in history. This cloud adapter does not implement the local SQLite engine's stage checkpoints/caching. A failed stage may require repeating the job; no general-purpose task-resume guarantee.
- Single-user password protection, HTTPS-only cookies for remote hosts, existing source/path validation and per-video file/duration limits. This is not a public multi-tenant offering; there is no individual account system, global retention policy, or privacy/abuse moderation program. Authorized operator must periodically review retained uploads, frames, results, model cache and metadata. Deleting a Volume or Dict is destructive; never delete active data casually.
- CPU-only processing. Cold start, model download and source network speed may add delay. Embedding the web UI is not a performance benchmark and there is no verified one-minute service-level agreement.
- TikTok/YouTube/Instagram can deny server access due to authentication, rights, geo restrictions or platform rate limits. This setup does not bypass login or access control and does not bundle account cookies or paid proxies. Caption-only results stay clearly source-labeled, and a denied/TikTok private video requires a permitted alternative (e.g. user-provided media). No full image understanding model is configured; existing OCR and frame/timeline analysis are supported.
- Provider-specific HTTP body, queue, storage and request limits may be lower than the application's 95 MiB upload cap (99,614,720 bytes) and 45-minute remote duration cap (`REMOTE_JOB_TIMEOUT=2700`). Local jobs may accept up to 60 minutes (`LOCAL_DURATION_MS=3600000`); verify against live workspace. `Function.spawn` and direct polling/volume behavior are implemented per the provider docs, but were not verified in a real Modal deployment here.

References: [Function invocation](https://modal.com/docs/guide/function-invocation-methods), [web endpoint timeouts](https://modal.com/docs/guide/webhook-timeouts), [Volume persistence](https://modal.com/docs/guide/volumes), [WSGI apps](https://modal.com/docs/guide/webhooks).

Local validation without an account: `python -m unittest -v test_modal_queue` with `requirements-web.txt` installed. It exercises authenticated API, enqueue, cancellation, max-five queue, idempotent result reuse, provider failure state and an actual isolated SRT parse/export with in-memory metadata and a local stand-in for Volume. Modal SDK 1.7.0 installed and module declaration import tested without account access. This does not simulate provider scheduling, external platform access, cloud latency, infrastructure billing or credentials.

## Owner-private hosted site

The hosted gateway can use a server-side `V2C_BACKEND_PASSWORD` and `V2C_OWNER_EMAIL` to establish a backend session for the authenticated Site owner. These values are secret runtime bindings, not browser assets. The gateway rejects a mismatched or anonymous platform identity, even if the Site audience later changes. Keep the owner-only platform access policy in place. Never commit or log the password or session secret. After initial provisioning, normal deployments reuse the existing Modal secret without rotating its password. The separate manual acceptance workflow uploads an authorized bundled clip.

## Billing and reconciliation

Admission reserves an estimate based on worker configuration. The public Modal
FunctionCall API does not expose per-call billed seconds. Worker elapsed time is
diagnostic only. After termination the unreconciled estimate continues to count
against the admission budget with status `estimated`.

From an authenticated owner session, submit a trusted per-job billing value for a
terminal job. For example, run this from the same origin in the browser developer
console and replace the job ID and example value with the verified ones:

```javascript
await fetch('/api/jobs/<job-id>/usage', {
  method: 'POST',
  headers: {'Content-Type': 'application/json', 'X-V2C': '1'},
  body: JSON.stringify({billed_seconds: 42.5})
}).then(response => response.json())
```

The browser supplies the same-origin session cookie and Origin header. The
endpoint publishes the reconciliation and returns `billing_state: reconciled`.
A later verified correction replaces the recorded value. An actual charge above
the estimate can block same-day admission with `budget_overrun`.
