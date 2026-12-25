# Video2Context

**Turn a video into timestamped Markdown for an AI assistant.** Video2Context transcribes speech, reads text from changing frames and puts both on one timeline. Share a compact document with your assistant and keep the detailed transcript on your PC.

**[Download for Windows x64 · v1.0.0 (125 MB)](https://github.com/m1kay0/video2context/releases/download/v1.0.0/Video2Context-1.0.0.exe)** · [SHA-256](https://github.com/m1kay0/video2context/releases/download/v1.0.0/SHA256SUMS.txt) · [Releases](https://github.com/m1kay0/video2context/releases) · [Patch notes](CHANGELOG.md) · [Run from source](#run-from-source)

![Video2Context desktop workspace with source controls and document preview](docs/images/video2context.png)

## Start here

1. Open `Video2Context-1.0.0.exe` on Windows 10 or 11. The unsigned executable unpacks its Python runtime on first launch. The interface is currently in Russian.
2. Select a local recording with **Выбрать файл** (Choose file) or paste a public YouTube URL. For a first run without a speech model, try the [sample subtitles](tests/synthetic_13min.srt).
3. Choose speech and screen analysis for a tutorial, or speech only for a podcast. Select the language that appears on screen. Click **Обработать** (Process).
4. Review the report for missing coverage. Start with `compact.md` and use the timestamps to check details against the original.

### What gets exported?

| File | When to use it |
| --- | --- |
| `compact.md` | Give an assistant a timeline with repeated content reduced. |
| `full.md` | Review the detailed text and screen events. |
| `speech.srt` | Load timed speech or imported subtitles into a player. |
| `events.jsonl` | Process individual events in another application. |
| `report.json` | Inspect warnings and processing coverage. |

For a long recording, set a token budget to split the output into parts. The estimate uses UTF-8 byte length. Actual token counts depend on the receiving model.

## How it works

- **Speech** · PyAV decodes local media. [faster-whisper](https://github.com/SYSTRAN/faster-whisper) runs on the CPU by default. Allow the initial download from Hugging Face if the selected model is missing.
- **Screen** · The app samples frames, detects changes and filters repeated text. The Windows build uses Windows OCR with installed language packs. Source users can install Tesseract and add it to PATH. Optional local Ollama support adds scene descriptions with `gemma3:4b`.
- **Captions** · Import SRT, WebVTT or timestamped text directly. For YouTube, yt-dlp may need a JavaScript runtime and FFmpeg. If a download fails, the app can try public captions. If those are unavailable, supply a local file you have permission to process.

**Privacy and cost.** No ChatGPT login or OpenAI API key is required. Local processing uses your computer and consumes no ChatGPT quota. Fetching online media and downloading models require internet access. Projects are stored under `%LOCALAPPDATA%\Video2Context` by default. Set `V2C_HOME` to choose another directory. Check exported text before sharing it with an online service.

**Limits.** A captions-only import cannot recover visuals. Brief frames can be missed, and OCR can misread numbers. Tables may appear as plain text. This version does not reconstruct spreadsheet cells or generate a narrative summary.

## Run from source

Install 64-bit Python 3.12 on Windows. Run `Install.cmd` once, then `Start.cmd`. To try the included 13-minute synthetic transcript without downloading a model, run these commands from the repository root in PowerShell.

```powershell
.\.venv\Scripts\python.exe cli.py --home .\demo-data run .\tests\synthetic_13min.srt --budget 800 --out .\demo-output
Get-Content .\demo-output\compact.md -Encoding utf8
```

### Build and test

Use a clean Python 3.12 x64 installation on PATH, .NET Framework 4.x with its C# compiler, and Windows Runtime metadata. The build downloads binary wheels, refreshes the package inventory and embeds the runtime and UI in one executable. Model weights stay separate.

```powershell
.\Build.cmd
.\.venv-build\Scripts\python.exe -m unittest -v
Start-Process .\outputs\Video2Context-1.0.0.exe -ArgumentList '--selftest' -Wait -PassThru
```

## Feedback

[Report a bug](https://github.com/m1kay0/video2context/issues/new) with your Windows version, app version, input format, expected result and the exact error. Remove personal paths, private URLs and transcripts. Track changes in the [changelog](CHANGELOG.md).
