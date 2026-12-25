# Changelog

Each tagged release has a dated entry here and matching patch notes on GitHub Releases. Add user-visible changes under **Unreleased** before cutting the next version. Use Added, Changed, Fixed and Known issues where relevant.

## Unreleased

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
