"""Remote-job adapter for the existing private Flask application.

The web container only submits/polls work. Job records, call IDs and cancel flags
are separate persistent keys; the worker commits its own result/media files.
"""
from __future__ import annotations

import json
from pathlib import Path
import re
import shutil
import time
import uuid

from engine import ACTIVE, DONE, encode, isolated, validate, versions, failure
from media import public_video_source
from budget import BudgetError
import telemetry
from web_contract import REMOTE_JOB_TIMEOUT as JOB_TIMEOUT
from web_contract import REMOTE_WORKER_TIMEOUT as WORKER_TIMEOUT
from web_contract import REMOTE_WEB_TIMEOUT as WEB_TIMEOUT

JOB_ID = re.compile(r"[a-f0-9]{32}")
LIMIT = 5


def provider_error_status(exc):
    name = type(exc).__name__
    if name in {"InputCancellation", "InputCancellationError"}:
        return "cancelled"
    if name == "FunctionTimeoutError":
        return "timeout"
    status = getattr(exc, "status_code", None)
    if status in (401, 403):
        return "forbidden"
    if status == 429:
        return "quota"
    if name in {"OutputExpiredError", "RemoteError", "ExecutionError", "UserCodeException",
                "FunctionCallError", "NotFoundError"}:
        return "failed"
    return "pending"


def poll_call(get):
    """Observe completion without inferring usage from execution time."""
    try:
        get()
    except Exception as exc:
        return {"state": provider_error_status(exc)}
    return {"state": "done"}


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

    def __init__(self, home, store, spawn, poll, *, refresh=lambda: None, budget=None, publish_budget=lambda: None, clock=time.time):
        self.home = Path(home)
        self.store = store
        self.spawn = spawn
        self.poll = poll
        self.refresh = refresh
        self.budget = budget
        self.publish_budget = publish_budget
        self.clock = clock

    max_duration_ms = JOB_TIMEOUT * 1000

    def recover_reservations(self):
        if self.budget is None:
            return
        changed = False
        for job, dispatched in self.budget.outstanding():
            row = self.store.get(job_key(job))
            if not dispatched:
                if row is not None and row["state"] == "queued":
                    update(self.store, job, state="interrupted", error="Выполнение задачи было прервано.")
                changed |= self.budget.settle(job, 0)
            elif row is None:
                changed |= self.budget.settle(job)
            elif row["state"] not in ACTIVE:
                changed |= self.budget.settle(job, row.get("billed_seconds"))
        if changed:
            self.publish_budget()

    def _row(self, job):
        row = self.store.get(job_key(job))
        if row is None:
            raise KeyError(job)
        row = dict(row)
        if row["state"] in ACTIVE:
            call_id = self.store.get("call:" + job)
            if call_id:
                observation = self.poll(call_id)
                reported_usage = observation.get("billed_seconds") if isinstance(observation, dict) else None
                terminal = observation.get("state") if isinstance(observation, dict) else observation
                if type(reported_usage) in (float, int) and 0 <= reported_usage <= 86400:
                    row = update(self.store, job, billed_seconds=reported_usage)
                # The worker always publishes result/state before returning.
                # A terminal provider error can occur before the worker starts.
                row = dict(self.store.get(job_key(job)) or row)
                if terminal in ("done", "failed", "timeout", "cancelled", "quota", "forbidden") and row["state"] in ACTIVE:
                    canceled = terminal == "cancelled" or self.store.get("cancel:" + job, False)
                    row = update(self.store, job,
                                 state="cancelled" if canceled else "failed",
                                 failure_code={
                                     "timeout": "provider_timeout", "quota": "provider_quota",
                                     "forbidden": "provider_forbidden",
                                 }.get(terminal, "provider_failed"),
                                 billed_seconds=reported_usage,
                                 stage="Остановка" if canceled else "Ошибка сервера",
                                 error="" if canceled else "Облачный исполнитель остановился. Проверьте лимиты и повторите.")
            # A request failure can happen after spawn but before the call ID is
            # recorded. Allow only a long stale timeout rather than start duplicate work.
            started_at = row.get("started_at")
            stale = (self.clock() - started_at > WORKER_TIMEOUT if started_at is not None
                     else self.clock() - row["created_at"] > 3 * 3600)
            if row["state"] in ACTIVE and stale:
                self.store["cancel:" + job] = True
                row = update(self.store, job, state="interrupted", error="Истёк срок облачной задачи.")
            elif row["state"] in ACTIVE and self.store.get("cancel:" + job, False):
                row = update(self.store, job, state="cancelling") if row["state"] != "cancelling" else row
        if self.budget is not None and row["state"] not in ACTIVE:
            if self.budget.settle(job, row.get("billed_seconds")):
                self.publish_budget()
                measured = self.budget.metrics(job)
                telemetry.record(job, "billing", attempt=row["attempt"], state=row["state"],
                                 billed_seconds=measured.get("billed_seconds"),
                                 cost_micro=measured.get("cost_actual_micro"),
                                 cost_variance_micro=measured.get("cost_variance_micro"))
        return row

    def reconcile_usage(self, job, report):
        """Apply a trusted provider report once the job is terminal."""
        row = self._row(job)
        if self.budget is None or row["state"] in ACTIVE:
            raise ValueError("Billing can only be reconciled for a terminal job.")
        seconds = report.get("billed_seconds")
        if type(seconds) not in (int, float) or not 0 <= seconds <= 86400:
            raise ValueError("Invalid billed seconds.")
        self.budget.settle(job, seconds, correction=True)
        self.publish_budget()
        result = self.budget.metrics(job)
        telemetry.record(job, "billing", attempt=row["attempt"], state=row["state"],
                         billed_seconds=result.get("billed_seconds"),
                         cost_micro=result.get("cost_actual_micro"),
                         cost_variance_micro=result.get("cost_variance_micro"))
        return result

    def find_request(self, request_id):
        if request_id is None:
            return None
        alias = self.store.get("request:" + request_id)
        if alias and self.store.get(job_key(alias)) is not None:
            return self._row(alias)
        for key, row in self.store.items():
            if isinstance(key, str) and key.startswith("job:") and row.get("request_id") == request_id:
                return self._row(row["id"])
        return None

    def alias_request(self, request_id, job):
        if request_id is not None:
            self.store["request:" + request_id] = job

    def get(self, job):
        return self._row(job)

    def list(self):
        rows = [self._row(key[4:]) for key, _ in self.store.items()
                if isinstance(key, str) and key.startswith("job:")]
        return sorted(rows, key=lambda x: x["created_at"], reverse=True)

    def enqueue(self, source, options=None, request_id=None):
        opts = dict(options or {})
        opts["_max_duration_ms"] = JOB_TIMEOUT * 1000
        # Defense in depth: no arbitrary local path or URL can reach a worker.
        if "://" in source:
            parsed = public_video_source(source)
            if not parsed:
                raise ValueError("Неподдерживаемая ссылка.")
            if opts.get("captions_only") and parsed[0] != "YouTube":
                raise ValueError("Captions-only jobs require a YouTube source.")
            source = parsed[1]
        else:
            path = Path(source).resolve()
            if not path.is_relative_to(self.home.resolve() / "imports"):
                raise ValueError("Укажите загруженный файл.")
        existing = self.find_request(request_id)
        if existing is not None:
            if existing["source"] != source or existing["options"] != opts:
                raise ValueError("Конфликт request_id")
            return existing["id"]
        rows = self.list()
        if sum(row["state"] in ACTIVE for row in rows) >= LIMIT:
            raise ValueError("Очередь заполнена.")
        if self.budget is None:
            raise BudgetError("budget_not_configured")
        if "://" in source and not opts.get("captions_only"):
            raise BudgetError("remote_duration_unknown")
        if "://" not in source and path.suffix.lower() not in {".txt", ".srt", ".vtt"}:
            from media import _probe
            try:
                duration = _probe(path)[0]
            except (OSError, ValueError, RuntimeError) as exc:
                raise BudgetError("remote_duration_invalid") from exc
            if not isinstance(duration, (int, float)) or not 0 < duration <= JOB_TIMEOUT * 1000:
                raise BudgetError("remote_duration_invalid")
        job = uuid.uuid4().hex
        self.budget.reserve(job, WORKER_TIMEOUT)
        row = {
            "id": job, "request_id": request_id, "source": source, "options": opts,
            "title": Path(source).name or source, "state": "queued", "stage": "Очередь",
            "completed": 0, "total": None, "seq": 0, "attempt": 0, "error": "",
            "detail": None, "created_at": self.clock(),
        }
        try:
            self.publish_budget()
            self.store[job_key(job)] = row
            if not self.budget.mark_dispatch(job):
                raise BudgetError("budget_storage_unavailable")
            # A confirmed durable dispatch marker precedes any provider charge.
            self.publish_budget()
        except Exception as exc:
            self.budget.settle(job, 0)
            if self.store.get(job_key(job)) is not None:
                update(self.store, job, state="interrupted", failure_code="budget_storage_unavailable")
            raise BudgetError("budget_storage_unavailable") from exc
        try:
            self.store["call:" + job] = self.spawn(job)
        except Exception:
            # A spawn may succeed remotely even if its response was lost. Set
            # a cancellation marker so that an already-starting input exits.
            self.store["cancel:" + job] = True
            update(self.store, job, state="failed", error="Не удалось поставить облачную задачу в очередь.")
            if self.budget.settle(job):
                self.publish_budget()
        return job

    def cancel(self, job):
        row = self._row(job)
        if row["state"] in ACTIVE:
            self.store["cancel:" + job] = True
            if self.store.get(job_key(job), {}).get("state") == "queued":
                update(self.store, job, state="cancelled", stage="Отменено")
            elif row["state"] == "running":
                update(self.store, job, state="cancelling")

    def billing(self, job):
        return self.budget.metrics(job) if self.budget is not None else {}

    def _call_still_running(self, job):
        status = self.poll(self.store["call:" + job])
        if isinstance(status, dict):
            status = status.get("state")
        return status not in {"done", "failed", "timeout", "cancelled", "quota", "forbidden"}

    def delete(self, job):
        row = self._row(job)
        call_id = self.store.get("call:" + job)
        uncertain_worker = (not call_id and row.get("started_at") is not None
                            and self.clock() - row["started_at"] <= WORKER_TIMEOUT)
        if row["state"] in ACTIVE or uncertain_worker or (call_id and self._call_still_running(job)):
            self.store["cancel:" + job] = True
            return False
        folder = self.home / "jobs" / job
        if folder.parent.is_symlink() or folder.is_symlink():
            raise ValueError("Unsafe job directory.")
        if folder.exists():
            shutil.rmtree(folder)
        keys = [key for key, value in self.store.items()
                if isinstance(key, str) and key.startswith("request:") and value == job]
        for key in (*keys, "call:" + job, "cancel:" + job, job_key(job)):
            if self.store.get(key) is not None:
                del self.store[key]
        return True

    def result(self, job):
        if self._row(job)["state"] not in DONE:
            raise ValueError("Результат пока недоступен.")
        # Completion can land after the request-level initial reload. Reload
        # again after observing the committed-success metadata.
        self.refresh()
        result = json.loads((self.home / "jobs" / job / "result.json").read_text(encoding="utf-8"))
        if self.budget is not None:
            result.setdefault("metrics", {}).update(self.budget.metrics(job))
        return result

    def close(self):
        pass


def run_job(home, store, job, *, commit, runner=isolated):
    """Run one real analysis and durably publish the result before marking ready."""
    home = Path(home)
    row = store.get(job_key(job))
    if row is None or row["state"] != "queued":
        return
    if store.get("cancel:" + job, False):
        update(store, job, state="cancelled", stage="Отменено")
        return
    update(store, job, state="running", stage="Подготовка", attempt=row["attempt"]+1, started_at=time.time())
    attempt = row["attempt"] + 1
    queue_wait_ms = max(0, round((time.time() - row["created_at"]) * 1000))
    telemetry.record(job, "state", attempt=attempt, state="running", duration_ms=queue_wait_ms)
    started = time.monotonic()
    stage = "Подготовка"
    stage_started = started
    timing = {}
    last_progress = 0.0
    last_change = started
    last_value = None
    max_gap = 0.0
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
        nonlocal stage, stage_started, last_progress, last_change, last_value, max_gap
        if cancelled():
            raise InterruptedError()
        now = time.monotonic()
        value = (name, completed, total)
        if value != last_value:
            max_gap = max(max_gap, now-last_change)
            last_change, last_value = now, value
        changed = name != stage
        if changed:
            telemetry.record(job, "stage_finished", stage=stage, attempt=attempt,
                             state="running", duration_ms=round((now-stage_started)*1000))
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
        if cancelled():
            raise InterruptedError()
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
        telemetry.record(job, "stage_finished", stage=stage, attempt=attempt,
                         state="running", duration_ms=round((now-stage_started)*1000))
        data.setdefault("metrics", {}).update(
            trace_id=job, request_id=job, processing_version=telemetry.PROCESSING_VERSION,
            queue_wait_ms=queue_wait_ms, stage_count=len(timing),
            max_no_progress_ms=round(max(max_gap, now-last_change)*1000), elapsed_s=round(now-started, 4),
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
        telemetry.record(job, "state", attempt=attempt, state=data["state"])
    except InterruptedError:
        update(store, job, state="cancelled", stage="Отменено")
    except Exception as exc:
        detail = failure(exc, stage)
        update(store, job, state="failed", detail=detail,
               error=detail["message"] + " " + detail["suggested_action"])
