#!/usr/bin/env python3
"""Score exported Video2Context artifacts against independently annotated events."""
import argparse
from difflib import SequenceMatcher
import json
import math
from pathlib import Path
import re
import statistics
import unicodedata
from urllib.parse import urlsplit, urlunsplit


URL_RE = re.compile(r"(?:https?://|www\.|github\.com/)[^\s<>|\"'`]+", re.IGNORECASE)
COMMAND_RE = re.compile(r"^(?:\$\s*|>\s*|PS\s+[^>]*>\s*)?((?:python3?|py|pip3?|uv|git|npm|npx|pnpm|yarn|curl|wget|docker|ffmpeg|pytest|node|bash|sh|cd|ls|mkdir|apt(?:-get)?)(?:\s+\S.*)?)$")


def normalize(text):
    return " ".join(unicodedata.normalize("NFKC", text).casefold().split())


def exact_command(text):
    # Keep case and punctuation: shell commands are not natural-language strings.
    return " ".join(text.strip().removeprefix("$").strip().split())


def exact_url(raw):
    raw = raw.strip().rstrip(".,;!?…»”’")
    while raw.endswith(")") and raw.count(")") > raw.count("("):
        raw = raw[:-1]
    if not raw.lower().startswith(("http://", "https://")):
        raw = "https://" + raw
    try:
        parsed = urlsplit(raw)
        if not parsed.hostname or parsed.username or parsed.password:
            return None
        return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), parsed.path or "/", parsed.query, parsed.fragment))
    except ValueError:
        return None


def canonical_resource(raw):
    # Use the same canonicalization for both versions' exports and the GT,
    # including validation of hosts, aliases, and reserved GitHub paths.
    from study import _clean_url
    detected = _clean_url(raw)
    return detected[1] if detected else None


def rate(n, d):
    return round(n / d, 6) if d else None


def prf(tp, actual, predicted):
    return {"tp": tp, "fn": actual - tp, "fp": predicted - tp,
            "precision": rate(tp, predicted), "recall": rate(tp, actual),
            "f1": rate(2 * tp, actual + predicted)}


def validate_event(e, default_kind=None):
    if not isinstance(e, dict):
        raise ValueError("Event must be an object")
    a, b = e.get("start_ms"), e.get("end_ms")
    if type(a) is not int or type(b) is not int or not 0 <= a < b or not isinstance(e.get("text"), str):
        raise ValueError(f"Invalid event interval/text: {e!r}")
    return {**e, "kind": e.get("kind", default_kind)}


def ground_truth(path, clip):
    doc = json.loads(path.read_text(encoding="utf-8"))
    if isinstance(doc, dict) and "clips" in doc:
        if clip is None and len(doc["clips"]) == 1:
            clip = next(iter(doc["clips"]))
        if clip not in doc["clips"]:
            raise ValueError(f"Choose --clip from {', '.join(doc['clips'])}")
        doc = doc["clips"][clip]
    if isinstance(doc, list):
        doc = {"events": doc}
    if not isinstance(doc, dict):
        raise ValueError("Ground truth must contain events or a list of intervals")
    if "events" in doc:
        events = [validate_event(e, "screen_text") for e in doc["events"]]
    else:
        events = [validate_event(e, "screen_text") for e in doc.get("screen", [])]
        events += [validate_event(e, "speech") for e in doc.get("speech", [])]
    if not events:
        raise ValueError("No annotated ground-truth intervals")
    for event in events:
        if event["kind"] not in ("screen_text", "speech"):
            raise ValueError(f"Unsupported GT kind {event['kind']!r}")
        if not normalize(event["text"]):
            raise ValueError("Ground-truth intervals must contain visible/spoken text")
        for key in ("commands", "urls"):
            if key in event and (not isinstance(event[key], list) or not all(isinstance(s, str) for s in event[key])):
                raise ValueError(f"Expected a list of strings in {key}")
    duration = doc.get("duration_ms", max(e["end_ms"] for e in events))
    if type(duration) is not int or duration < max(e["end_ms"] for e in events):
        raise ValueError("Invalid annotated duration")
    return events, duration


def match(gt, predictions, *, similarity=0.8, overlap=0.5, boundary=False):
    """Maximum cardinality, one-to-one matching (no duplicate credit)."""
    adjacency = []
    norm_gt = [normalize(e["text"]) for e in gt]
    norm_pred = [normalize(e["text"]) for e in predictions]
    for i, g in enumerate(gt):
        candidates = []
        for j, p in enumerate(predictions):
            start_delta = abs(g["start_ms"] - p["start_ms"])
            inter = max(0, min(g["end_ms"], p["end_ms"]) - max(g["start_ms"], p["start_ms"]))
            fraction = inter / (g["end_ms"] - g["start_ms"])
            if (boundary and start_delta > 1000) or (not boundary and fraction < overlap):
                continue
            sim = SequenceMatcher(None, norm_gt[i], norm_pred[j], autojunk=False).ratio()
            if sim >= similarity:
                candidates.append((-sim, -fraction, start_delta, j))
        adjacency.append([x[-1] for x in sorted(candidates)])
    assigned = {}
    # Iterative augmenting paths avoid recursion limits for long recordings.
    for i in sorted(range(len(gt)), key=lambda k: (len(adjacency[k]), k)):
        queue, seen_gt, previous = [i], {i}, {}
        for g in queue:
            free = None
            for p in adjacency[g]:
                if p in previous:
                    continue
                previous[p] = g
                if p not in assigned:
                    free = p
                    break
                other = assigned[p]
                if other not in seen_gt:
                    seen_gt.add(other)
                    queue.append(other)
            if free is not None:
                reverse = {g2: p2 for p2, g2 in assigned.items()}
                p = free
                while p is not None:
                    g2 = previous[p]
                    assigned[p] = g2
                    p = reverse.get(g2)
                break
    return sorted((i, j) for j, i in assigned.items())


def error_percentiles(values):
    if not values:
        return {"p50_ms": None, "p95_ms": None, "max_ms": None}
    values = sorted(values)
    return {"p50_ms": statistics.median(values), "p95_ms": values[math.ceil(0.95 * len(values)) - 1], "max_ms": values[-1]}


def event_metrics(gt, pred, similarity, overlap):
    if not gt:
        return None
    pairs = match(gt, pred, similarity=similarity, overlap=overlap)
    boundaries = match(gt, pred, similarity=similarity, overlap=overlap, boundary=True)
    start = [abs(gt[i]["start_ms"] - pred[j]["start_ms"]) for i, j in pairs]
    end = [abs(gt[i]["end_ms"] - pred[j]["end_ms"]) for i, j in pairs]
    metrics = prf(len(pairs), len(gt), len(pred))
    metrics.update({"ground_truth_count": len(gt), "predicted_count": len(pred),
                    "boundary_start_1s": prf(len(boundaries), len(gt), len(pred)),
                    "matched_start_error": error_percentiles(start), "matched_end_error": error_percentiles(end),
                    "matched_mean_similarity": (round(statistics.mean(SequenceMatcher(None, normalize(gt[i]["text"]), normalize(pred[j]["text"]), autojunk=False).ratio() for i, j in pairs), 6) if pairs else None),
                    "short_events_lt_1s": {"expected": sum(e["end_ms"] - e["start_ms"] < 1000 for e in gt),
                                             "matched": sum(gt[i]["end_ms"] - gt[i]["start_ms"] < 1000 for i, _ in pairs)},
                    "matches": [{"gt_start_ms": gt[i]["start_ms"], "prediction_id": pred[j].get("id"), "pred_start_ms": pred[j]["start_ms"]} for i, j in pairs]})
    return metrics


def set_metrics(expected, observed):
    expected, observed = set(expected), set(observed)
    return {**prf(len(expected & observed), len(expected), len(observed)),
            "expected_count": len(expected), "observed_count": len(observed),
            "missing": sorted(expected - observed), "unexpected": sorted(observed - expected)}


def numeric(value):
    return value if type(value) in (float, int) and math.isfinite(value) and value >= 0 else None


def performance(report, duration):
    m = report.get("metrics", {})
    minutes = duration / 60000
    results = {"duration_ms": duration, "state": report.get("state"), "cache_hit": m.get("cache_hit"), "stage_seconds": m.get("stage_seconds")}
    for k in ("elapsed_s", "frames_decoded", "frames_checked", "frames_saved", "ocr_calls", "ocr_errors", "ocr_empty"):
        value = numeric(m.get(k))
        results[k] = value
        results[k + "_per_video_min"] = rate(value, minutes) if value is not None else None
    return results


def token_metrics(run_dir, report, tokenizer_name):
    keys = ("tokenizer", "approximate", "full_tokens", "compact_tokens", "parts", "exact_token_counts", "savings_percent")
    out = {"reported": {k: report[k] for k in keys if k in report}}
    if not tokenizer_name:
        return out
    try:
        import tiktoken
        tokenizer = tiktoken.get_encoding(tokenizer_name)
    except Exception as exc:
        out["actual"] = {"available": False, "tokenizer": tokenizer_name, "error_type": type(exc).__name__}
        return out
    files = sorted(run_dir.glob("*.md"))
    out["actual"] = {"available": True, "tokenizer": tokenizer_name, "files": {}}
    for p in files:
        content = p.read_text(encoding="utf-8")
        actual = len(tokenizer.encode_ordinary(content))
        estimate = math.ceil(len(content.encode("utf-8")) / 3)
        out["actual"]["files"][p.name] = {"tokens": actual, "bytes_div_3_ceil": estimate, "actual_div_estimated": rate(actual, estimate)}
    return out


def score(run_dir, gt, duration, similarity=0.8, overlap=0.5, tokenizer=None):
    events = [validate_event(json.loads(line)) for line in (run_dir / "events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    report = json.loads((run_dir / "report.json").read_text(encoding="utf-8"))
    screen = [e for e in events if e["kind"] == "screen_text"]
    speech = [e for e in events if e["kind"] == "speech"]
    expected_commands = {exact_command(c) for e in gt for c in e.get("commands", [])}
    expected_urls = {exact_url(c) for e in gt for c in e.get("urls", [])}
    if None in expected_urls:
        raise ValueError("Invalid GT URL")
    found_commands, found_urls = set(), set()
    for e in screen:
        for line in e["text"].splitlines():
            candidate = COMMAND_RE.fullmatch(line.strip())
            if candidate:
                found_commands.add(exact_command(candidate.group(1)))
            elif line.strip().startswith(("$ ", "> ")):
                found_commands.add(exact_command(line.strip().lstrip("> ").lstrip("$ ")))
            elif exact_command(line) in expected_commands:
                found_commands.add(exact_command(line))
    for e in screen + speech:
        found_urls.update(url for u in URL_RE.findall(e["text"]) if (url := exact_url(u)))
    resources = None
    resource_path = run_dir / "resources.json"
    if resource_path.is_file():
        resource_doc = json.loads(resource_path.read_text(encoding="utf-8"))
        resources = {url for r in resource_doc["resources"] if (url := canonical_resource(r["url"]))}
    return {"screen_text": event_metrics([e for e in gt if e["kind"] == "screen_text"], screen, similarity, overlap),
            "speech": event_metrics([e for e in gt if e["kind"] == "speech"], speech, similarity, overlap),
            "commands_exact": set_metrics(expected_commands, found_commands),
            "urls_exact_text": set_metrics(expected_urls, found_urls),
            "urls_canonical_resources": set_metrics({url for u in expected_urls if (url := canonical_resource(u))}, resources) if resources is not None else None,
            "performance": performance(report, duration), "tokens": token_metrics(run_dir, report, tokenizer),
            "event_interval_coverage": coverage(events, duration),
            "report_window_matches_gt": report.get("start_ms", 0) == 0 and report.get("end_ms", report.get("duration_ms")) == duration,
            "warnings": report.get("warnings", [])}


def coverage(events, duration):
    out = {}
    for kind in ("speech", "screen_text", "visual_change", "sound", "gap"):
        cursor = total = 0
        for e in sorted((e for e in events if e["kind"] == kind), key=lambda e: e["start_ms"]):
            end = min(e["end_ms"], duration)
            total += max(0, end - max(cursor, e["start_ms"]))
            cursor = max(cursor, end)
        out[kind] = {"union_ms": total, "fraction": rate(total, duration)}
    return out


def medians(runs):
    keys = ("elapsed_s_per_video_min", "frames_saved_per_video_min", "ocr_calls_per_video_min", "ocr_errors_per_video_min")
    return {key: statistics.median(values) if (values := [r["performance"][key] for r in runs if r["performance"][key] is not None]) else None for key in keys}


def markdown(result):
    groups = (result["baseline_runs"], result["runs"])
    def median_path(runs, *path):
        values = []
        for run in runs:
            value = run
            for key in path:
                value = value.get(key) if isinstance(value, dict) else None
            if numeric(value) is not None:
                values.append(value)
        return statistics.median(values) if values else None
    rows = ["# Baseline vs patched", "", "Values are medians across the supplied runs; — means unavailable.", "",
            "| Metric | Baseline | Patched |", "|---|---:|---:|"]
    fields = [("Screen text recall", "screen_text", "recall"), ("Screen text precision", "screen_text", "precision"),
              ("Screen text F1", "screen_text", "f1"), ("Start boundary F1 ±1s", "screen_text", "boundary_start_1s", "f1"),
              ("Matched start p95 (ms)", "screen_text", "matched_start_error", "p95_ms"),
              ("Command exact-match recall", "commands_exact", "recall"), ("Command exact-match F1", "commands_exact", "f1"),
              ("Canonical URL recall", "urls_canonical_resources", "recall"), ("Canonical URL F1", "urls_canonical_resources", "f1"),
              ("Elapsed seconds / video minute", "performance", "elapsed_s_per_video_min"),
              ("Frames saved / video minute", "performance", "frames_saved_per_video_min"),
              ("OCR calls / video minute", "performance", "ocr_calls_per_video_min"),
              ("OCR errors", "performance", "ocr_errors"),
              ("Tokens full (reported)", "tokens", "reported", "full_tokens"), ("Tokens compact (reported)", "tokens", "reported", "compact_tokens")]
    for label, *path in fields:
        vals = [median_path(runs, *path) for runs in groups]
        rows.append(f"| {label} | " + " | ".join(f"{v:.4g}" if v is not None else "—" for v in vals) + " |")
    return "\n".join(rows) + "\n"


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--ground-truth", "--gt", type=Path, required=True)
    p.add_argument("--clip")
    p.add_argument("--run-dir", type=Path, action="append", required=True, help="repeat to score multiple runs")
    p.add_argument("--baseline-dir", type=Path, action="append", default=[])
    p.add_argument("--similarity", type=float, default=0.8)
    p.add_argument("--overlap", type=float, default=0.5)
    p.add_argument("--tokenizer", help="optional tiktoken encoding (e.g. cl100k_base)")
    p.add_argument("--out", type=Path)
    p.add_argument("--format", choices=("json", "markdown"), default="json")
    ns = p.parse_args(argv)
    if not (0 < ns.similarity <= 1 and 0 < ns.overlap <= 1):
        p.error("thresholds must be in (0, 1]")
    gt, duration = ground_truth(ns.ground_truth, ns.clip)
    runs = [score(folder, gt, duration, ns.similarity, ns.overlap, ns.tokenizer) for folder in ns.run_dir]
    baseline = [score(folder, gt, duration, ns.similarity, ns.overlap, ns.tokenizer) for folder in ns.baseline_dir]
    result = {"schema_version": 1, "clip": ns.clip, "thresholds": {"text_similarity": ns.similarity, "gt_overlap_fraction": ns.overlap, "boundary_tolerance_ms": 1000},
              "runs": runs, "baseline_runs": baseline,
              "performance_medians": {"runs": medians(runs), "baseline_runs": medians(baseline)}}
    payload = markdown(result) if ns.format == "markdown" else json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if ns.out:
        ns.out.write_text(payload, encoding="utf-8")
    else:
        print(payload, end="")


if __name__ == "__main__":
    main()
