"""Run an offline synthetic media comparison through Flask and the real queue."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time
import zipfile


def summarize(archive, reference, clip_id):
    from bench import event_metrics, normalize

    with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
        report = json.loads(bundle.read("report.json"))
        events = [json.loads(line) for line in bundle.read("events.jsonl").splitlines()]
    hidden = reference["hidden_variant"]["replacements"] if clip_id == "REF-25S-H1" else {}
    ground = {"speech": [], "screen_text": []}
    table = None
    for event in reference["events"]:
        kind = event["modality"]
        if kind == "table":
            table = hidden.get(event["event_id"], event)
            interval = (event["start_ms"], event["end_ms"])
            continue
        ground["speech" if kind == "speech" else "screen_text"].append({
            "text": hidden.get(event["event_id"], event["text"]),
            "start_ms": event["start_ms"], "end_ms": event["end_ms"],
        })
    speech_events = [event for event in events if event["kind"] == "speech"]
    screen_events = [event for event in events if event["kind"] == "screen_text"]
    table_events = [e for e in screen_events if e["start_ms"] < interval[1] and e["end_ms"] > interval[0]]
    observed = set(re.findall(r"\w+", normalize(" ".join(e["text"] for e in table_events))))
    cells = [cell for row in [table["columns"], *table["rows"]] for cell in row]
    table_hits = sum(normalize(cell) in observed for cell in cells)
    screen_non_table = [e for e in screen_events if e not in table_events]
    speech = event_metrics(ground["speech"], speech_events, similarity=0.8, overlap=0.5)
    screen = event_metrics(ground["screen_text"], screen_non_table, similarity=1.0, overlap=0.5)
    metrics = report.get("metrics", {})
    return {
        "clip_id": clip_id, "duration_ms": report["duration_ms"], "state": report["state"],
        "asr_calls": metrics.get("asr_calls"), "ocr_calls": metrics.get("ocr_calls"),
        "elapsed_s": metrics.get("elapsed_s"), "stage_seconds": metrics.get("stage_seconds"),
        "speech_matches": speech["tp"], "speech_expected": speech["ground_truth_count"],
        "screen_exact_matches": screen["tp"], "screen_expected": screen["ground_truth_count"],
        "table_cells_detected": table_hits, "table_cells_expected": len(cells),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--checkout", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--contracts", type=Path, required=True)
    parser.add_argument("--clip", type=Path, required=True)
    parser.add_argument("--variant", choices=("REF-25S-V1", "REF-25S-H1"), default="REF-25S-V1")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.checkout = args.checkout.resolve(strict=True)
    sys.path.insert(0, str(args.checkout))
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
    from webapp import create_app

    reference = json.loads(args.contracts.read_text(encoding="utf-8-sig"))["reference_clips"][0]
    origin = "http://localhost:8080"
    headers = {"Origin": origin, "X-V2C": "1"}
    password = "offline-reference-fixture"
    data = args.clip.read_bytes()
    with tempfile.TemporaryDirectory() as temp:
        app = create_app(temp, password, origin)
        try:
            with app.test_client() as client:
                login = client.post("/api/login", base_url=origin, headers=headers, json={"password": password})
                if login.status_code != 200:
                    raise RuntimeError("Local login failed.")
                uploaded = client.post("/api/uploads", data=data, base_url=origin,
                                       headers=headers | {"X-Filename": args.clip.name})
                if uploaded.status_code != 200:
                    raise RuntimeError(f"Local upload returned {uploaded.status_code}.")
                submitted = client.post("/api/jobs", base_url=origin, headers=headers,
                                        json={"upload": uploaded.json["id"], "ocr_lang": "ru", "language": "ru"})
                if submitted.status_code != 201:
                    raise RuntimeError(f"Local job returned {submitted.status_code}.")
                route = "/api/jobs/" + submitted.json["id"]
                deadline = time.monotonic() + 180
                while time.monotonic() < deadline:
                    details = client.get(route, base_url=origin).json
                    if details["state"] not in {"queued", "running", "cancelling"}:
                        break
                    time.sleep(.1)
                else:
                    raise TimeoutError("Local job did not finish.")
                if details["state"] in {"completed", "partial"}:
                    response = client.get(route + "/export", base_url=origin)
                    result = summarize(response.data, reference, args.variant)
                    frames = client.get(route + "/frames", base_url=origin).json
                    result["frame_count"] = len(frames)
                    result["media_range_status"] = client.get(
                        route + "/media", base_url=origin, headers={"Range": "bytes=0-31"}).status_code
                else:
                    result = {"clip_id": args.variant, "state": details["state"],
                              "error_code": details.get("error_code")}
        finally:
            app.extensions["v2c_engine"].close()
    result["clip_sha256"] = hashlib.sha256(data).hexdigest()
    result["environment"] = "local_flask_synthetic"
    with args.output.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    main()
