# Video2Context OCR and export benchmark

This benchmark measures **video processing artifacts**, not competitor performance or cloud speed. It is not a real-world validation by itself. Generated videos are silent, independent, and contain original synthetic screen text; ASR accuracy cannot be inferred. Add manually annotated human-permitted footage to measure real-world video/speech performance.

## 1. Generate inputs

Run in the repository root on the benchmark machine (Python 3.10+, Pillow, FFmpeg with libx264, and a monospace font with Cyrillic glyphs, preferably DejaVu Sans Mono). This developer workflow is independent of the public app; an ordinary app user does not need these tools.

```bash
python bench/generate.py --out /tmp/v2c-bench-input
```

This produces `terminal.mp4`, `table.mp4`, `overlay.mp4` (90 seconds each, 1920×1080 at 30 fps), `4k.mp4` (10 seconds, 3840×2160 at 30 fps), and `ground_truth.json`. `--clip terminal` selects a subset (repeatable); `--quick` compresses longer states into 0.9-second intervals, preserving 0.3/0.6-second overlays, for a smoke test only. Font name and SHA-256 are recorded in the annotation file; use `--font` to pin the same font across machines. Differences in FFmpeg/font versions may change encoded bytes or rasterization. Compare using the exact same generated files across revisions.

Ground truth is independent of OCR output: each interval specifies the literal rendered lines including table separators, exact commands, and exact URLs. The 4K case intentionally uses the same absolute text size as 1080p (small relative text). No video files are committed. The program performs no network video downloads.

## 2. Run the application on the same inputs

Example for an installed developer environment with OCR/ASR dependencies and models available:

```bash
python cli.py --home /tmp/v2c-bench-home-a run /tmp/v2c-bench-input/terminal.mp4 --mode balanced --language ru --model base --device cpu --ocr-lang ru --out /tmp/v2c-bench-run-a --budget 0
```

Use a new home and output folder per measured run to avoid reuse of cached analysis and exported files. In an isolated environment, pre-stage any required ASR/OCR models via the project's permitted installation procedure (`--allow-download` is an explicit opt-in). Keep identical input paths/content, language, mode, hardware, dependencies, models and model initialization conditions for baseline and candidate versions. Record the commit, OS, CPU/GPU, FFmpeg, Python, OCR/ASR versions, and whether models were cold or warm. Repeat three or more times per clip/configuration, preferably alternating baseline/candidate order. The CLI may export a partial job: inspect the report's state and warnings; partial runs are failures for a full-video acceptance test, even if some metrics appear high. Do not mix cache hits into a cold-processing comparison.

## 3. Score exports

```bash
python bench.py --ground-truth /tmp/v2c-bench-input/ground_truth.json --clip terminal --run-dir /tmp/v2c-bench-run-a --baseline-dir /tmp/v2c-bench-baseline-a --out /tmp/v2c-bench-score.json
```

`--run-dir` and `--baseline-dir` are repeatable and report all individual scores as well as median performance. Each folder needs `events.jsonl` and `report.json`; `resources.json` is scored separately when present. Optional `--tokenizer cl100k_base` computes token counts using installed `tiktoken` and its encoding data, otherwise the report's labeled estimates remain available. No tokenizer counts are fabricated if the optional dependency/data is unavailable. The encoding is only a comparison proxy, not necessarily the tokenizer of an eventual LLM.

The scorer also accepts a JSON array of events (`start_ms`, `end_ms`, `text`, optional `kind`, `commands`, `urls`), or an object with `duration_ms` and `events`, or `screen` and optional `speech`. With multi-clip generated ground truth, use `--clip`.

### Metric definitions

- **Event recall / precision / F1:** one-to-one maximum-cardinality pairing of annotated/predicted events of the same kind (`screen_text` or `speech`). A pair requires intersection coverage ≥ 50% **of the GT interval** and normalized text similarity ≥ 0.8 (Unicode NFKC, casefold, whitespace collapse, Python SequenceMatcher with autojunk disabled). Duplicates are false positives. A prediction spanning a long interval can match only one GT event. Both thresholds are configurable (`--overlap`, `--similarity`).
- **Start-boundary F1 ±1 second:** independent one-to-one pairing requiring the same text threshold and an absolute start-time difference ≤ 1000 ms, without overlap requirement. Matched event start/end absolute errors give p50/p95/max (p95 uses nearest rank). Boundary scores do not mean OCR content was correctly sustained over the whole interval.
- **Commands:** unique exactly matching strings extracted from screen OCR after whitespace collapse and prompt removal, with case/punctuation preserved. Candidate extraction uses explicit shell prompts, recognized command prefixes, or an exact annotated line. This is a conservative line-based heuristic, not arbitrary terminal parsing. Repetition frequency is not scored here.
- **URLs:** unique exact links extracted from speech/screen text, retaining case-sensitive path, query and fragment, with case-normalized hostname and optional missing scheme normalized to HTTPS. Separately score canonical resources from resources.json where query/fragment stripping and GitHub repository-root normalization are expected; report absent index as `null`. These benchmark canonicalization rules do not imply that a URL was opened or verified.
- **Performance:** report elapsed seconds, frames decoded/checked/saved, OCR calls/errors/empty results, normalized per minute of the independently annotated input. Missing counters or undefined ratios are `null`, never assumed zero. `cache_hit`, `stage_seconds`, state and warning diagnostics are also exported when present; `report_window_matches_gt` verifies the intended whole-video window. Per-minute timings do not predict hosted queue/network latency.
- **Token budget:** retain full/compact/part counts and whether estimated; optional exact per-file tokenizer counts are separate. A token-saving percentage is not a wall-clock or quality improvement claim.

### Acceptance comparison

Check recall, precision and boundary metrics by scenario, especially 0.3/0.6-second overlays, subtle numerical table changes, and 4K small text, rather than averaging away a failure. Compare command and URL exact match separately. Inspect false positives, missed events, partial-state reports, gaps and OCR failures before accepting speed improvements. Establish production thresholds from measured needs and representative authorized media, not from assumptions or synthetic fixture perfection.

## 4. Tests and verified smoke run

```bash
python -m unittest -v test_bench
python bench/generate.py --out /tmp/v2c-bench-smoke --clip overlay --quick
ffprobe -v error -select_streams v:0 -show_entries stream=width,height,nb_frames,duration -of json /tmp/v2c-bench-smoke/overlay.mp4
```

The generator smoke test was verified at 1920×1080, 108 frames, 3.600 seconds. The scorer unit tests use explicit fixtures to validate matching, duplicate penalties, boundaries, exact commands/URLs and absent metrics. These checks are **not a measured end-to-end OCR benchmark** and must not be presented as one. A baseline/candidate pipeline run is still required to claim an actual accuracy or speed change.

Use `--gt` as shorthand for `--ground-truth`; pass `--format markdown` for a concise baseline-vs-patched table instead of the full JSON record. The JSON includes per-kind interval-union coverage and the number of short (<1 second) annotated screen states matched, as well as optional actual-to-estimated token count ratios. Coverage is an event-interval measure, not proof that all underlying frames were inspected.

## 5. Alpha.3 pilot snapshot (2026-12-26)

Compared the pre-patch media engine from `v2-web` (parent `1174cab`) against the alpha.3 pilot. Identical generated video files; isolated temporary folders, balanced mode, CPU, English Tesseract language package only (Russian unavailable on this benchmark machine), no audio, no external video requests. One run per revision per fixture, not a statistically robust median. Both revisions' raw results were exported using the same updated exporter to isolate media processing. Wall time excludes the export and queue/network delay.

| Fixture | Strict screen recall before → after | Strict precision before → after | Exact commands before → after | Exact URLs before → after | Processing time before → after |
|---|---:|---:|---:|---:|---:|
| Terminal, 90 s | 2/5 → 2/5 | 2/7 → 2/7 | 4/4 → 4/4 | 1/1 → 1/1 | 7.41 → 9.11 s (1.23×) |
| Table, 90 s | 0/5 → 1/5 | 0/8 → 1/8 | N/A | 1/2 → 1/2 | 8.37 → 12.46 s (1.49×) |
| 4K, 10 s | 1/3 → 1/3 | 1/3 → 1/3 | 1/1 → 1/1 | 1/1 → 1/1 | 6.95 → 5.96 s (0.86×) |

Strict matching uses the default 0.8 text similarity and 50% ground-truth temporal overlap. Cyrillic in the bilingual fixtures is necessarily poorly recognized without the Russian language pack. All six media runs completed, with zero OCR errors reported by the new reader. A separate injected-error unit test confirms that OCR attempts continue after a single failed frame; the job truthfully remains partial because that frame was not analyzed.

**Decision:** experimental improvement only. The proposed general screen recall and exact URL acceptance targets were not met across all fixtures. The 1080p OCR cost increased; 4K timing from one run is not proof of a performance gain. No audio accuracy, real-world videos, multi-frame ROI/voting, table cell reconstruction, competitor parity, or cloud queue speed was measured. Re-run with Russian/English traineddata and manually annotated media before claiming production readiness.
