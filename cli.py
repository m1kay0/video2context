"""Video2Context command line. Run python cli.py run --help for options."""
import argparse
import json
from pathlib import Path
import sys
import time

from diagnostics import clean
from engine import ACTIVE, DONE, CHOICES, DEFAULTS, Engine


def export(result, destination, budget):
    from exporter import render, write
    root = Path(destination or ("Video2Context-" + result["job_id"][:10])).resolve()
    print(write(render(result, budget=budget), root))


def main(argv=None):
    parser = argparse.ArgumentParser(description="Video2Context")
    parser.add_argument("--home", help="Каталог данных, по умолчанию V2C_HOME")
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("list")
    run = commands.add_parser("run")
    run.add_argument("source")
    for key, allowed in CHOICES.items():
        run.add_argument("--" + key, choices=allowed, default=DEFAULTS[key])
    run.add_argument("--start-ms", type=int, default=0)
    run.add_argument("--end-ms", type=int, default=0)
    run.add_argument("--ocr-lang", default="ru")
    run.add_argument("--vision", action="store_true")
    run.add_argument("--vision-model", default="gemma3:4b")
    run.add_argument("--allow-download", action="store_true")
    run.add_argument("--tiktok-session", action="store_true")
    run.add_argument("--youtube-session",action="store_true",help="Собственная сессия youtube.cookies.txt")
    run.add_argument("--instagram-session",action="store_true",help="Собственная сессия instagram.cookies.txt")
    run.add_argument("--captions-only",action="store_true",help="Только публичные субтитры YouTube")
    run.add_argument("--request-id")
    retry = commands.add_parser("retry")
    save = commands.add_parser("export")
    for p in (retry, save):
        p.add_argument("id")
    for p in (run, retry, save):
        p.add_argument("--out")
        p.add_argument("--budget", type=int, default=0)
    ns = parser.parse_args(argv)
    if getattr(ns, "budget", 0) < 0:
        parser.error("--budget >= 0")
    eng = Engine(ns.home)
    job = None
    try:
        if ns.action == "list":
            print(json.dumps(eng.list(), indent=2, ensure_ascii=False))
            return 0
        if ns.action == "run":
            options = {k: getattr(ns, k) for k in (*DEFAULTS, "vision_model")}
            job = eng.enqueue(ns.source, options, ns.request_id)
        elif ns.action == "retry":
            job = eng.retry(ns.id)
        else:
            job = ns.id
        print(job, file=sys.stderr)
        seq = -1
        while ns.action != "export":
            row = eng.get(job)
            if seq != row["seq"]:
                seq = row["seq"]
                print(row["state"], row["stage"], row["completed"],
                      "/", row["total"] or "?", file=sys.stderr)
            if row["state"] not in ACTIVE:
                if row["state"] not in DONE:
                    detail=row.get("detail")
                    if detail:
                        print("[{}] retryable={} ".format(detail["code"],detail["retryable"]),
                              clean(detail["message"]),clean(detail["suggested_action"]),file=sys.stderr)
                        if "session" in detail.get("actions",[]):
                            print("--"+detail["platform"].lower()+"-session",file=sys.stderr)
                        if "captions" in detail.get("actions",[]) and not row["options"].get("captions_only"):
                            print("--captions-only",file=sys.stderr)
                    else:
                        print(clean(row["error"] or row["state"]), file=sys.stderr)
                    return 1
                break
            time.sleep(.2)
        result = eng.result(job)
        for warning in result.get("warnings", []):
            print(clean(warning), file=sys.stderr)
        export(result, ns.out, ns.budget)
        return 0 if result["state"] == "completed" else 2
    except KeyboardInterrupt:
        if job and ns.action != "export":
            eng.cancel(job)
        return 130
    finally:
        eng.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        sys.exit(clean(str(exc)))

