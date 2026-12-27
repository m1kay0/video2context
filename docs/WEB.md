# Video2Context 2.0.0-alpha.4 — private web workspace

This is an experimental, single-user web service, not a publicly deployed SaaS.

**Hosted interface:** [Video2Context](https://video2context.opal-vale-6407.chatgpt.site). This site is privately published, with no local processing or installation required. The server-side proxy returns an explicit unavailable state until the authorized Modal backend is deployed and configured. See [Modal operator guide](../deploy/MODAL.md). The normal user does not need to use the commands below.
The stable desktop version remains on the main branch.

## Run on a machine with Docker and Docker Compose

1. Clone the `v2-web` branch of the repository.
2. Create a local `.env` file (ignored by Git). Choose your own long unique password:

    ```dotenv
    V2C_PASSWORD=replace-with-your-own-long-random-password
    V2C_PUBLIC_ORIGIN=http://localhost:8080
    ```

3. Run `docker compose up -d --build`.
4. Open **http://localhost:8080** and sign in with your password.

The container includes Python, Node.js 24, yt-dlp, FFmpeg, Tesseract (English, Russian, Ukrainian, Polish and Spanish) and faster-whisper. The model weights download on the first job that needs them; a persistent data volume retains models, uploads, results and the SQLite queue. The computer or server running Docker does the work, not the browser.

Open the ordinary website in a browser. No PWA or client installation is required. Native installers remain on the stable desktop release.

## Use a remote machine

Deploy the same Docker Compose stack on a server you control. By default the service is only reachable on server loopback. For a private test without a public domain, use an encrypted SSH tunnel from the client:

```bash
ssh -N -L 8080:127.0.0.1:8080 your-user@your-server
```

Then use the same local URL above. The client can disconnect; the queue lives on the server.

For a public domain, set `V2C_PUBLIC_ORIGIN=https://your-domain.example` and configure an HTTPS reverse proxy that preserves the Host header and supports uploads of up to 95 MiB. Keep port 8080 bound to loopback; configure a private firewall/VPN or access control. The app does not support multiple users or public sign-ups. Do not expose it directly on the Internet before hardening and reviewing it. Any remote machine, storage or GPU may incur costs; no external service was provisioned by this change.

## Source run (alternative)

Use Python 3.12, Node.js 24, FFmpeg and Tesseract installed on the server.

```bash
python -m venv .venv
source .venv/bin/activate
pip install -r requirements-web.txt
export V2C_PASSWORD='your-own-strong-password'
export V2C_PUBLIC_ORIGIN=http://localhost:8080
python webapp.py
```

Windows PowerShell equivalents: `\.venv\Scripts\Activate.ps1` and
`$env:V2C_PASSWORD = 'your-own-strong-password'`. The source default data folder is `web-data/`; set `V2C_HOME` to change it. Never commit your password or uploaded data.

## Implemented

- Installable browser workspace, authentication, persistent queue and library.
- One active isolated worker (up to five active/queued jobs); cancel from the browser.
- Public single-video URL ingestion on supported platforms, or upload authorized media and timestamped text.
- SHA-256 deduplication for uploaded files, and reuse of completed/active jobs for matching URL/file and settings. Explicit refresh reprocesses; it is not an implicit online freshness check.
- Server-side transcription, OCR, saved evidence frames and existing extractive notes/resource exports. ZIP export and timestamped transcripts.
- Real elapsed time and processing-stage metrics; optional smaller Whisper model trades accuracy for speed.
- Same-origin writes, signed HttpOnly session cookie, private data routes, upload-size and queue limits, and job deadline. Files and job options are validated. One shared private account only; not a multi-tenant security boundary.

## Limits and performance

- No cloud account, domain, GPU or paid API was provisioned. The Docker default uses CPU if CUDA is unavailable; no promise of 30–90 seconds for a five-minute video.
- The model may require a significant first-run download. Benchmarks must separate model cold start, download, ASR, OCR and total elapsed time. The existing worker still runs ASR and frame analysis sequentially inside a job; later profiling will guide parallelization.
- YouTube/TikTok access restrictions remain. The server does not circumvent them. The web service deliberately does not accept browser cookies or a TikTok password. Use allowed public media or an authorized local file if a platform denies access.
- The 95 MiB upload cap and one-hour video limit are initial conservative defaults. Download size checks are best effort where platform metadata is unavailable; quota monitoring and stronger resource isolation are required for a public release.
- The existing notes are extractive, not a generative summary. Cross-source synthesis, automatic categories, table reconstruction, repository inspection, API integration, multi-user isolation, backup/retention and production observability remain future work.

## Tests

```bash
python -m unittest -v
```

The web integration tests cover authentication and origin validation, content-addressed uploads,
actual subtitle import through the persistent engine, project reuse, export, and rejecting arbitrary
server paths and unsupported job options. Browser QA should also use the included synthetic
`tests/number.mp4` (4 seconds, video only), then a representative authorized five-minute spoken video before release.

HTTPS deployments require an explicit `V2C_PUBLIC_ORIGIN` and an independently
generated `V2C_SESSION_SECRET` of at least 32 characters. Local HTTP on loopback
can use an ephemeral session key. Keep both the password and the session key
server-side.

The standalone web service emits JSON job telemetry to stderr. Set
`V2C_TELEMETRY=off` to disable these records. Cost and billing fields are null
when no billing measurement is available.

Optional retention is configured with V2C_RETENTION_HOURS. Once enabled,
authenticated requests trigger a periodic sweep of expired terminal job
directories. Deleting a running job requests cancellation first. Repeat deletion
after the worker has stopped. Shared uploads remain until their last job is
removed.

The application checks the data-directory size against V2C_STORAGE_BYTES
(default 4 GiB) before accepting an upload. Remote admission requires
V2C_DAILY_MICRO, V2C_MONTHLY_MICRO, and V2C_MICRO_PER_SECOND. These values
are integer micro-units in the same currency. An unknown final charge retains
the original estimate in budget totals. Caps set here do not replace the
provider account's spending limit.

## Offline and authorized acceptance

Run the offline suite with local Whisper weights only:

```powershell
$env:HF_HUB_OFFLINE = '1'
python -m unittest -v
python -m deploy.browser_acceptance --browser 'C:/Program Files/Google/Chrome/Application/chrome.exe'
```

The Chrome runner starts a temporary loopback service and a fresh browser profile.
For Windows OCR without Tesseract, the packaged WinRT helper can be built from
`pack/Ocr.cs` using the compiler command in `Build.cmd`. The real OCR test probes
the application engine rather than assuming an executable on PATH. Linux CI
installs Tesseract before running the suite.

Use `deploy/reference_video.py` with a Cyrillic font and two local mono 16 kHz
PCM16 recordings to render the 25-second fixture. Without recordings it produces
a visual-only fixture for contract tests. Keep hidden specifications and clips
outside the checkout. The renderer writes a SHA-256 manifest. The offline
reference runner scores only the reports after analysis; expected annotations
are never sent to the application or its models.

The authenticated Modal backend requires known prices and a configured budget
before it queues work. Full video links with unknown duration are rejected before
dispatch. Upload an authorized file of at most 45 minutes for full remote analysis.
The local standalone service retains a 60-minute media limit.

For authorized live acceptance, first run `python -m deploy.acceptance --help`.
The command takes an HTTPS origin, an authorized local clip, an existing
`runs.csv` header and a full deployed revision. Use `--dry-run` to validate inputs
without a network request. Only an explicit live run appends observations.

To disable new remote admissions, remove the daily or monthly budget setting.
This keeps local standalone processing available. Keep the pre-migration SQLite
backup for rollback, and restore it only with the writer stopped. Preserve the
current ledger separately before restoring an older snapshot for audit.

See [Billing and reconciliation](../deploy/MODAL.md#billing-and-reconciliation)
for the authenticated owner usage endpoint and verified billing inputs.
