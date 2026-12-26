# Video2Context

**Turn videos into searchable, timestamped learning materials.** Video2Context transcribes speech, reads text from changing frames, highlights useful passages, and extracts mentioned links and GitHub repositories. Keep the transcript and notes on your PC, or share compact context with an AI assistant.

**[Download the latest verified Windows x64 release](https://github.com/m1kay0/video2context/releases/latest)** · [Patch notes](CHANGELOG.md) · [Run from source](#run-from-source)

Source version: **1.1.2**. The download page lists the most recently published binary and SHA-256 checksum.

![Video2Context desktop workspace with source controls and document preview](docs/images/video2context.png)

## Start here

1. Open the Windows x64 executable from Releases on Windows 10 or 11. The unsigned executable unpacks its Python runtime on first launch. The interface is currently in Russian.
2. Select a local recording with **Выбрать файл** (Choose file) or paste a public YouTube, TikTok or Instagram Reel URL. For a first run without a speech model, try the [sample subtitles](tests/synthetic_13min.srt).
3. Choose speech and screen analysis for a tutorial, or speech only for a podcast. Select the language that appears on screen. Click **Обработать** (Process).
4. Review the report for missing coverage. Start with `notes.md` for a quick overview, `transcript.txt` for the complete speech transcript, or `resources.md` for links detected in speech and screen text. Use timestamps to verify details against the original.

### What gets exported?

| File | When to use it |
| --- | --- |
| `notes.md` | Read local extractive study highlights with timestamps (not a generative AI summary). |
| `transcript.txt` | Read the available speech transcript with timestamps. |
| `resources.md` | Review collected links and repository mentions with source attribution. |
| `resources.json` | Import detected resources into another tool. |
| `compact.md` | Give an assistant a timeline with repeated content reduced. |
| `full.md` | Review the detailed text and screen events. |
| `speech.srt` | Load timed speech or imported subtitles into a player. |
| `events.jsonl` | Process individual events in another application. |
| `report.json` | Inspect warnings and processing coverage. |

For a long recording, set a token budget to split the output into parts. The estimate uses UTF-8 byte length. Actual token counts depend on the receiving model.

## How it works

- **Speech** · PyAV decodes local media. [faster-whisper](https://github.com/SYSTRAN/faster-whisper) runs on the CPU by default. Allow the initial download from Hugging Face if the selected model is missing.
- **Screen** · The app samples frames, detects changes and filters repeated text. The Windows build uses Windows OCR with installed language packs. Source users can install Tesseract and add it to PATH. Optional local Ollama support adds scene descriptions with `gemma3:4b`.
- **Online video** · The existing yt-dlp downloader accepts individual public YouTube videos, TikTok videos (including supported short links) and Instagram Reels. No shared accounts or bypass of platform access controls. Platform restrictions can cause downloads to fail.
- **Notes and resources** · Extractive highlights and links are generated from saved speech and screen text without an extra model or API. Duplicate repository links are grouped; no repository content is fetched or verified.
- **Captions** · Import SRT, WebVTT or timestamped text directly. For YouTube, yt-dlp may need a JavaScript runtime and FFmpeg. If a download fails, the app can try public captions. If those are unavailable, supply a local file you have permission to process.

**Privacy and cost.** No ChatGPT login or OpenAI API key is required. Local processing uses your computer and consumes no ChatGPT quota. Fetching online media and downloading models require internet access. Projects are stored under `%LOCALAPPDATA%\Video2Context` by default. Set `V2C_HOME` to choose another directory. Check exported text before sharing it with an online service.

**Limits.** A captions-only import cannot recover visuals. Brief frames can be missed, and OCR can misread numbers. Tables may appear as plain text. This version does not reconstruct spreadsheet cells, perform semantic or generative summarization, search for related videos, or analyze repository contents. New social URL ingestion can fail due to platform access or extractor changes; use an authorized local recording as a fallback.

## Run from source

Install 64-bit Python 3.12 on Windows. Run `Install.cmd` once, then `Start.cmd`. To try the included 13-minute synthetic transcript without downloading a model, run these commands from the repository root in PowerShell.

```powershell
.\.venv\Scripts\python.exe cli.py --home .\demo-data run .\tests\synthetic_13min.srt --budget 800 --out .\demo-output
Get-Content .\demo-output\notes.md -Encoding utf8
```

### Build and test

Use a clean Python 3.12 x64 installation on PATH, .NET Framework 4.x with its C# compiler, and Windows Runtime metadata. The build downloads binary wheels, refreshes the package inventory and embeds the runtime and UI in one executable. Model weights stay separate.

```powershell
.\Build.cmd
.\.venv-build\Scripts\python.exe -m unittest -v
Start-Process .\outputs\Video2Context-1.1.2.exe -ArgumentList '--selftest' -Wait -PassThru
```

## Roadmap

- Structured table extraction from video frames and editable spreadsheet export.
- Source-grounded AI summaries, multi-video research, and author disagreement tracking.
- Self-organizing knowledge library with repository verification, classification and analysis.
- Incremental processing and performance benchmarks before a wider public launch.

## Feedback

[Report a bug](https://github.com/m1kay0/video2context/issues/new) with your Windows version, app version, input format, expected result and the exact error. Remove personal paths, private URLs and transcripts. Track changes in the [changelog](CHANGELOG.md).

## Online access and session safety

Only use public videos you have permission to process. The default request uses no personal session. Video2Context never reads browser profiles. If YouTube asks you to confirm you are human, complete that step yourself on the official site. The app cannot solve a CAPTCHA or bypass DRM, login, membership, age or regional restrictions.

Where the site's rules permit it, sign in with your own account. Use a trusted local browser export tool restricted to the current site and select Netscape HTTP Cookie File format. Avoid full-profile exports and online converters. Exporting a session can violate platform rules or expose your account. If in doubt, use a local recording.

Save the file under `%LOCALAPPDATA%\Video2Context` or your configured data directory (`V2C_HOME` or CLI `--home`). Select the session checkbox for that source before submitting.

| Source | Local file | CLI flag |
| --- | --- | --- |
| YouTube | `youtube.cookies.txt` | `--youtube-session` |
| TikTok (full video URL) | `tiktok.cookies.txt` | `--tiktok-session` |
| Instagram Reels | `instagram.cookies.txt` | `--instagram-session` |

Treat these files like passwords. Keep them out of cloud sync, logs, support tickets and Git. The app reads up to 1 MiB, imports matching unexpired site cookies into memory for HTTPS and leaves your original file untouched. A manual retry reuses that job's session setting. Delete the file after processing and revoke the session on the site if exposed.

**Full video remains the default.** Choose **Только субтитры** or pass `--captions-only` for public YouTube captions. This choice preserves your analysis mode for the next full run. Captions alone provide no visual coverage. A session cannot guarantee access. Only temporary network errors and rate limits get up to two automatic retries. A Retry-After over 30 seconds stops automatic retries.

The Windows release bundles Node.js 24. For source installations use Node.js 22+ or Deno 2.3+ and install the pinned yt-dlp and EJS dependencies together. Open Settings for the detected versions. The optional curl-cffi transport is not bundled. No impersonation fallback is enabled.
