"""Explicit operator-only acceptance run against an authorized HTTPS instance."""
import argparse
import csv
from datetime import datetime, timezone
from getpass import getpass
import hashlib
import io
import os
import re
import uuid
import zipfile
from pathlib import Path
import time
from urllib.parse import quote, urlsplit

import requests


def arguments(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("clip", type=Path)
    parser.add_argument("runs", type=Path, help="Existing runs.csv with the research header")
    parser.add_argument("--revision", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dry-run", action="store_true", help="Validate local inputs only.")
    parser.add_argument("--password-env", action="store_true", help="Read V2C_PASSWORD in authorized CI.")
    args = parser.parse_args(argv)
    base = args.origin.rstrip("/")
    origin = urlsplit(base)
    if (origin.scheme != "https" or not origin.hostname or origin.username is not None
            or origin.path or origin.query or origin.fragment):
        parser.error("Use an HTTPS origin without credentials or a path.")
    if not re.fullmatch(r"[a-fA-F0-9]{40}", args.revision):
        parser.error("Supply the full deployed revision SHA.")
    try:
        with args.runs.open(newline="", encoding="utf-8-sig") as file:
            fields = next(csv.reader(file), [])
        if not {"run_id", "revision", "outcome", "started_at_utc"} <= set(fields):
            parser.error("Invalid runs.csv header.")
        if not args.clip.is_file() or not 0 < args.clip.stat().st_size <= 95 * 1024**2:
            parser.error("Clip must be within the 95 MiB limit.")
    except OSError as exc:
        parser.error(str(exc))
    if args.output.exists() or not args.output.parent.is_dir():
        parser.error("Export must be a new path in an existing directory.")
    return args, base, fields


def main(argv=None):
    args, base, fields = arguments(argv)
    if args.dry_run:
        return
    password = os.getenv("V2C_PASSWORD") if args.password_env else getpass("Web password: ")
    if not password:
        raise ValueError("A web password is required.")
    data = args.clip.read_bytes()
    started = datetime.now(timezone.utc).isoformat()
    clock = time.monotonic()
    with requests.Session() as session:
        session.trust_env = False
        session.headers.update({"Origin": base, "X-V2C": "1"})

        def call(method, route, **kwargs):
            result = session.request(method, base + "/api/" + route, timeout=145,
                                     allow_redirects=False, **kwargs)
            if not 200 <= result.status_code < 300:
                raise RuntimeError(f"{route} returned HTTP {result.status_code}")
            return result

        status = call("GET", "session").json()
        call("POST", "login", json={"password": password})
        upload = call("POST", "uploads", data=data,
                      headers={"X-Filename": quote(args.clip.name)}).json()
        uploaded_at = datetime.now(timezone.utc).isoformat()
        job = call("POST", "jobs", json={"upload": upload["id"], "request_id": uuid.uuid4().hex}).json()["id"]
        if not re.fullmatch(r"[a-f0-9]{32}", job):
            raise ValueError("Unexpected job ID from server.")
        deadline = time.monotonic() + 3000
        while True:
            result = call("GET", "jobs/" + job).json()
            state = result["state"]
            if state not in {"queued", "running", "cancelling"}:
                break
            if time.monotonic() > deadline:
                call("POST", "jobs/" + job + "/cancel", json={})
                state = "client_timeout"
                break
            time.sleep(2)
        if state in {"completed", "partial"}:
            archive = call("GET", f"jobs/{job}/export").content
            with zipfile.ZipFile(io.BytesIO(archive)) as bundle:
                if not {"report.json", "events.jsonl", "notes.md"} <= set(bundle.namelist()):
                    raise ValueError("Incomplete export.")
                exported = json.loads(bundle.read("report.json"))
                if exported["state"] != state:
                    raise ValueError("Reported and exported states do not match.")
            frames = call("GET", f"jobs/{job}/frames").json()
            if frames:
                call("GET", f"jobs/{job}/frames/{int(frames[0])}")
            if result.get("has_media"):
                media = call("GET", f"jobs/{job}/media", headers={"Range": "bytes=0-31"}, stream=True)
                with media:
                    if media.status_code != 206:
                        raise ValueError("Media endpoint did not honor the byte range.")
            with args.output.open("xb") as file:
                file.write(archive)
        metrics = result.get("metrics") or {}
        with args.runs.open("a", newline="", encoding="utf-8") as file:
            csv.DictWriter(file, fieldnames=fields, extrasaction="ignore").writerow({
                "run_id": job, "revision": args.revision, "source_kind": "authorized_upload",
                "input_sha256": hashlib.sha256(data).hexdigest(), "input_bytes": len(data),
                "started_at_utc": started, "processing_version": status["version"],
                "full_ready_ms": round((time.monotonic() - clock) * 1000),
                "outcome": state, "partial": state == "partial",
                "upload_complete_ts": uploaded_at, "duration_s": result["duration_ms"]/1000 if "duration_ms" in result else None,
                "queue_wait_ms": metrics.get("queue_wait_ms"),
                "worker_billed_seconds": metrics.get("billed_seconds"),
                "worker_wall_ms": round(metrics["elapsed_s"]*1000) if "elapsed_s" in metrics else None,
                "notes": "Billing reported by backend." if metrics.get("billed_seconds") is not None
                         else "Billing not reconciled; estimated reserve retained for remote work.",
            })


if __name__ == "__main__":
    main()
