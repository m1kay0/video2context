"""Remote-job adapter for the existing private Flask application.

The web container only submits/polls work. Job records, call IDs and cancel flags
are separate persistent keys; the worker commits its own result/media files.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import time
import uuid

from engine import ACTIVE, DONE, encode, isolated, validate, versions, failure
from media import public_video_source

JOB_ID = re.compile(r"[a-f0-9]{32}")
LIMIT = 5
# A web request is never held open for video processing.
JOB_TIMEOUT = 45 * 60


def job_key(job):
    if not isinstance(job, str) or not JOB_ID.fullmatch(job):
        raise KeyError(job)
    return "job:" + job


def update(store, job, **fields):
    key = job_key(job)
    row = store.get(key)
    if row is None:
        raise KeyError(job)
    row = dict(row)
    row.update(seq=row.get("seq", 0) + 1, **fields)
    store[key] = row
    return row


class RemoteEngine:
    """Engine-compatible API; the provider's durable call runs even after logout."""

    def __init__(self, home, store, spawn, poll, *, refresh=lambda: None):
        self.home = Path(home)
        self.store = store
        self.spawn = spawn
        self.poll = poll
        self.refresh = refresh

    def _row(self, job):
        row = self.store.get(job_key(job))
        if row is None:
            raise KeyError(job)
        row = dict(row)
        if row["state"] in ACTIVE:
            call_id = self.store.get("call:" + job)
            if call_id:
                terminal = self.poll(call_id)
                # The worker always publishes result/state before returning.
                # A terminal provider error can occur before the worker starts.
                row = dict(self.store.get(job_key(job)) or row)
                if terminal in ("done", "failed") and row["state"] in ACTIVE:
                    canceled = self.store.get("cancel:" + job, False)
                    row = update(self.store, job,
                                 state="cancelled" if canceled else "failed",
                                 stage="Остановка" if canceled else "Ошибка сервера",
                                 error="" if canceled else "Облачный исполнитель остановился. Проверьте лимиты и повторите.")
            # A request failure can happen after spawn but before the call ID is
            # recorded. Allow only a long stale timeout rather than start duplicate work.
            if row["state"] in ACTIVE and time.time() - row["created_at"] > 3 * 3600:
                row = update(self.store, job, state="failed", error="Истёк срок облачной задачи.")
            elif row["state"] in ACTIVE and self.store.get("cancel:" + job, False):
                row.update(state="cancelling")
        return row

    def get(self, job):
        return self._row(job)

    def list(self):
        rows = [self._row(key[4:]) for key, _ in self.store.items()
                if isinstance(key, str) and key.startswith("job:")]
        return sorted(rows, key=lambda x: x["created_at"], reverse=True)

    def enqueue(self, source, options=None, request_id=None):
        opts = dict(options or {})
        rows = self.list()
        if request_id:
            for row in rows:
                if row.get("request_id") == request_id:
                    if row["source"] != source or row["options"] != opts:
                        raise ValueError("Конфликт request_id")
                    return row["id"]
        if sum(row["state"] in ACTIVE for row in rows) >= LIMIT:
            raise ValueError("Очередь заполнена.")
        # Defense in depth: no arbitrary local path or URL can reach a worker.
        if "://" in source:
            parsed = public_video_source(source)
            if not parsed:
                raise ValueError("Неподдерживаемая ссылка.")
            source = parsed[1]
        else:
            path = Path(source).resolve()
            if not path.is_relative_to(self.home.resolve() / "imports"):
                raise ValueError("Укажите загруженный файл.")
        job = uuid.uuid4().hex
        self.store[job_key(job)] = {
            "id": job, "request_id": request_id, "source": source, "options": opts,
            "title": Path(source).name or source, "state": "queued", "stage": "Очередь",
            "completed": 0, "total": None, "seq": 0, "attempt": 0, "error": "",
            "detail": None, "created_at": time.time(),
        }
        try:
            self.store["call:" + job] = self.spawn(job)
        except Exception:
            # A spawn may succeed remotely even if its response was lost. Set
            # a cancellation marker so that an already-starting input exits.
            self.store["cancel:" + job] = True
            update(self.store, job, state="failed", error="Не удалось поставить облачную задачу в очередь.")
        return job

    def cancel(self, job):
        row = self._row(job)
        if row["state"] in ACTIVE:
            self.store["cancel:" + job] = True

    def result(self, job):
        if self._row(job)["state"] not in DONE:
            raise ValueError("Результат пока недоступен.")
        # Completion can land after the request-level initial reload. Reload
        # again after observing the committed-success metadata.
        self.refresh()
        return json.loads((self.home / "jobs" / job / "result.json").read_text(encoding="utf-8"))

    def close(self):
        pass


def run_job(home, store, job, *, commit, runner=isolated):
    """Run one real analysis and durably publish the result before marking ready."""
    home = Path(home)
    row = store.get(job_key(job))
    if row is None or row["state"] not in ACTIVE:
        return
    if store.get("cancel:" + job, False):
        update(store, job, state="cancelled", stage="Отменено")
        return
    update(store, job, state="running", stage="Подготовка", attempt=row["attempt"]+1)
    started = time.monotonic()
    stage = "Подготовка"
    stage_started = started
    timing = {}
    last_progress = 0.0
    last_cancel_check = float("-inf")
    is_cancelled = False

    def cancelled():
        nonlocal last_cancel_check, is_cancelled
        now = time.monotonic()
        if not is_cancelled and now - last_cancel_check >= 1:
            last_cancel_check = now
            is_cancelled = bool(store.get("cancel:" + job, False))
        return is_cancelled

    def progress(name, completed, total):
        nonlocal stage, stage_started, last_progress
        if cancelled():
            raise InterruptedError()
        now = time.monotonic()
        changed = name != stage
        if changed:
            timing[stage] = round(timing.get(stage, 0) + now-stage_started, 4)
            stage, stage_started = name, now
        if changed or now-last_progress >= 1:
            update(store, job, stage=name, completed=completed, total=total)
            last_progress = now

    folder = home / "jobs" / job
    source = row["source"]
    opts = dict(row["options"])
    opts["_timeout_s"] = min(opts.get("_timeout_s") or JOB_TIMEOUT, JOB_TIMEOUT)
    # No website cookies, browser profiles, external model APIs or GPU charges.
    opts.update(device="cpu", tiktok_session=False, vision=False)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        if "://" not in source:
            local = Path(source).resolve()
            if not local.is_relative_to(home.resolve() / "imports") or not local.is_file():
                raise FileNotFoundError("Загруженный файл недоступен.")
        elif not public_video_source(source):
            raise ValueError("Источник не поддерживается.")
        data = runner(source, folder, opts, progress, cancelled, lambda *_: None)
        data["events"] = validate(data["events"])
        data["video_path"] = str(data.get("video_path") or "")
        data.update(v=1, job_id=job, source=source, options=opts, versions=versions(),
                    title=data.get("title") or row["title"],
                    state="partial" if data.get("partial") else "completed")
        data.setdefault("warnings", [])
        now = time.monotonic()
        timing[stage] = round(timing.get(stage, 0) + now-stage_started, 4)
        data.setdefault("metrics", {}).update(elapsed_s=round(now-started, 4),
            stage_seconds=timing, cache_hit=False, cached_stages=[], execution="cloud")
        if store.get("cancel:" + job, False):
            raise InterruptedError()
        tmp = folder / "result.tmp"
        tmp.write_text(encode(data), encoding="utf-8")
        tmp.replace(folder / "result.json")
        commit()
        if store.get("cancel:" + job, False):
            raise InterruptedError()
        update(store, job, state=data["state"], title=data["title"],
               stage="Готово", completed=1, total=1)
    except InterruptedError:
        update(store, job, state="cancelled", stage="Отменено")
    except Exception as exc:
        detail = failure(exc, stage)
        update(store, job, state="failed", detail=detail,
               error=detail["message"] + " " + detail["suggested_action"])
