# Changelog

Each tagged release has a dated entry here and matching patch notes on GitHub Releases. Add user-visible changes under **Unreleased** before cutting the next version. Use Added, Changed, Fixed and Known issues where relevant.

## Unreleased

## 1.1.2 — 2026-12-26

- Distinguish bot checks, access restrictions, missing formats, HTTP 403, rate limits and connection failures across desktop, browser and CLI.
- Add opt-in site-specific session files for YouTube and Instagram alongside TikTok. YouTube captions remain a separate explicit choice.
- Keep the selected analysis mode after a failure. Retry only temporary network errors and throttling, respecting Retry-After.
- Redact sensitive diagnostic data and check the embedded Python, Node.js, yt-dlp and EJS versions during release builds.
- Platform availability still varies. No login or anti-bot bypass is included.

## 1.1.1 — 2026-12-26

- Update yt-dlp to 2026.12.12 and include Node.js 24 with the official Windows build for supported YouTube JavaScript processing.
- Fail explicitly when YouTube refuses media access; never silently substitute subtitles for full analysis.
- Validate that full online analysis receives a video stream; accept empty WebVTT cues without reporting them as damaged.
- Add opt-in, local TikTok-only session support for full public video links. Credentials are not stored in job metadata or exports; platform access restrictions still apply.
- Refresh the embedded Python runtime on upgrade.

## 1.1.0 — 2026-12-26

Learning workflow update: process more public video links and get useful, timestamped learning materials without additional cloud tokens.

### Added

- Import public TikTok video links (including supported short links) and Instagram Reels alongside YouTube and local files.
- `notes.md`: local extractive study highlights drawn from the actual transcript and OCR events with timestamps.
- `transcript.txt`: readable timestamped speech transcript independent of screen events.
- `resources.md` and `resources.json`: collect and deduplicate explicit web and GitHub repository links from speech and screen text, retaining evidence attribution.
- Dedicated document choices for the new outputs in the desktop workspace.

### Changed

- New notes and resource exports are generated from existing saved projects as well as newly processed recordings; no additional speech recognition or cloud inference is required to produce them.
- The Windows executable, native application version and release workflow are bumped to 1.1.0.
- Updated source documentation and fallback guidance for unsupported or unavailable online media.

### Known issues

- Video-platform downloads may fail because of access restrictions, region, or changing extractors. Use an authorized local file when necessary. Only public, individual supported video links are accepted.
- Study notes are extractive, not a generative AI synthesis. Links are detected, not verified or fetched; OCR errors and unsaid/unshown links may lead to omissions.
- Native table reconstruction, related-video research, multi-source synthesis, and a self-organizing knowledge library remain planned.

## 1.0.0 — 2026-12-25

First public release of Video2Context for Windows x64.

### Added

- Import local video, audio, SRT, WebVTT and timestamped transcripts. Try public YouTube links or import captions directly.
- Transcribe speech locally with faster-whisper and match it to text detected on screen.
- Filter repeated screen text and optionally describe selected frames through a local Ollama model.
- Export compact and full Markdown, JSONL events, SRT subtitles and a processing report. Split long outputs using an estimated token budget.
- Reopen local projects from the desktop interface or run batch jobs from the command line.

### Known issues

- YouTube may reject downloads. A captions-only result has no visual coverage.
- The interface is currently in Russian. OCR accuracy depends on image quality and installed languages. Table structure is not preserved.
