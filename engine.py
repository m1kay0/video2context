"""Single-worker durable queue. SQLite owns raw results, edits and stage checkpoints."""
import errno
import hashlib
import multiprocessing as mp
import signal
from importlib.metadata import version, PackageNotFoundError
import json
import os
from pathlib import Path
import platform
import re
import shutil
import sqlite3
import threading
import telemetry
import time
import uuid

DEFAULTS = dict(mode="balanced", language="auto", model="base", device="auto",
                start_ms=0, end_ms=0, ocr_lang="ru", vision=False, allow_download=False, tiktok_session=False)
CHOICES = dict(mode=("speech", "balanced", "detail"),
               language=("auto", "ru", "en", "uk", "pl", "es"),
               model=("tiny", "base", "small"), device=("auto", "cpu", "cuda"))
DONE = {"completed", "partial"}
ACTIVE = {"running", "queued", "cancelling"}
KINDS = {"speech", "screen_text", "visual_change", "sound", "gap"}


def encode(x):
    return json.dumps(x, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def digest(x):
    return hashlib.sha256(encode(x).encode()).hexdigest()


def validate(events, final=True):
    if not isinstance(events, list):
        raise ValueError("Ожидается список событий")
    ids = set()
    for e in events:
        a, b = e.get("start_ms"), e.get("end_ms")
        if type(a) is not int or type(b) is not int or a < 0 or a >= b:
            raise ValueError(f"Недопустимый интервал {a}–{b}")
        if final and (not e.get("id") or e["id"] in ids):
            raise ValueError("Нет ID или повтор ID события")
        ids.add(e.get("id"))
        if e.get("kind") not in KINDS or not isinstance(e.get("text"), str):
            raise ValueError("Ошибка формата события")
    if not final:
        return events
    return sorted(events, key=lambda x: (x["start_ms"], x["id"]))


def versions():
    info = {"engine": "1.1.1", "python": platform.python_version()}
    for package in ("Pillow", "faster-whisper", "ctranslate2", "opencv-python-headless", "opencv-python",
                    "yt-dlp", "easyocr", "numpy", "av", "rapidocr-onnxruntime", "onnxruntime"):
        try:
            info[package] = version(package)
        except PackageNotFoundError:
            pass
    script = Path(__file__).with_name("media.py")
    if script.exists():
        info["media"] = hashlib.sha256(script.read_bytes()).hexdigest()
    return info


def failure(exc, stage):
    if isinstance(exc, WorkerError):
        return {'stage': stage, **exc.detail}
    msg = str(exc)[:800] or type(exc).__name__
    lower = msg.lower()
    source_code = getattr(exc, "source_code", None)
    if source_code in {"source_forbidden", "source_restricted", "source_unavailable", "source_rate_limited"}:
        code = source_code
        hint = "Повторите позже или выберите разрешённый локальный файл."
    elif isinstance(exc, TimeoutError):
        code, hint = "timeout", "Повторите с более коротким видео или меньшей моделью."
    elif "whisper" in lower and ("не найдена" in lower or "отсутствует" in lower):
        code, hint = "model_missing", "Установите локальную модель Whisper перед повтором."
    elif "403" in lower:
        code, hint = "source_forbidden", "Проверьте доступ к источнику или используйте локальный файл."
    elif any(term in lower for term in ("доступ без авторизации", "private video", "age-restricted", "members-only", "sign in")):
        code, hint = "source_restricted", "Используйте разрешённый локальный файл."
    elif isinstance(exc, FileNotFoundError):
        code, hint = "missing", "Проверьте путь к файлу и наличие компонентов."
    elif isinstance(exc, MemoryError) or "out of memory" in msg.lower():
        code, hint = "memory", "Выберите CPU и модель tiny."
    elif getattr(exc, "errno", None) == errno.ENOSPC:
        code, hint = "disk", "Освободите место в каталоге данных."
    elif isinstance(exc, PermissionError):
        code, hint = "access", "Проверьте доступ к файлу."
    elif type(exc).__name__ == "InvalidDataError":
        code, hint = "invalid_media", "Проверьте, что файл воспроизводится и содержит видео или звук."
    elif isinstance(exc, ImportError):
        code, hint = "module", "Проверьте установку зависимостей."
    else:
        code, hint = "analysis", "Проверьте источник и параметры анализа."
    msg = re.sub(r"(?i)https?://\S+|hf_[a-z0-9]+|(?:authorization|token|cookie|password)\s*[:=].*", "…", msg)
    msg = re.sub(r"(?i)(?:[a-z]:[\\/]|/(?:home|users|data|tmp|root|opt|var|usr)/)[^'\"" + r"\r\n]+", "…", msg)
    return dict(code=code, stage=stage, message=msg, retryable=code not in {"model_missing", "source_forbidden", "source_restricted", "source_unavailable", "access", "module", "invalid_media"},
                suggested_action=hint)


class WorkerError(Exception):
    def __init__(self, detail):
        self.detail = detail
        super().__init__(detail["message"])


def _windows_job(proc):
    """Keep the per-task subprocess tree separate from the GUI and other jobs."""
    if os.name != "nt":
        return None
    import ctypes as c
    from ctypes import wintypes as w

    class Limits(c.Structure):
        _fields_ = [("times", c.c_longlong * 2), ("flags", w.DWORD),
                    ("working_set", c.c_size_t * 2), ("active", w.DWORD),
                    ("affinity", c.c_size_t), ("priority", w.DWORD), ("sched", w.DWORD),
                    ("io", c.c_ulonglong * 6), ("memory", c.c_size_t * 4)]

    k = c.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = w.HANDLE
    job = k.CreateJobObjectW(None, None)
    if not job:
        return None
    handle = w.HANDLE(job)
    limits = Limits()
    limits.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    if (k.SetInformationJobObject(handle, 9, c.byref(limits), c.sizeof(limits))
            and k.AssignProcessToJobObject(handle, w.HANDLE(proc.sentinel))):
        return lambda: k.CloseHandle(handle)
    # A host may prohibit nested jobs. We can still terminate our worker.
    k.CloseHandle(handle)
    return None


def _child(pipe, source, folder, opts, analyzer):
    """Child cannot write to our database. Only JSON messages go back to parent."""
    if os.name != "nt":
        os.setsid()
    else:
        import ctypes
        ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    stage, emitted = "import", 0
    stopped = False

    def send(*message):
        pipe.send_bytes(encode(message).encode())

    def cancelled():
        nonlocal stopped
        if not stopped and pipe.poll():
            stopped = pipe.recv_bytes() == b"cancel"
        return stopped

    def progress(name, done, total):
        nonlocal stage, emitted
        now = time.monotonic()
        if stage != name or now - emitted >= .1 or total == done:
            emitted, stage = now, name
            send("progress", name, done, total)

    def checkpoint(name, events):
        send("checkpoint", name, events)
        if pipe.recv_bytes() != b"ok":
            raise InterruptedError()

    try:
        if pipe.recv_bytes() != b"start":
            return
        if analyzer is None:
            from media import analyze as analyzer
        data = analyzer(source, folder, dict(opts, _checkpoint=checkpoint), progress, cancelled)
        data["video_path"] = str(data.get("video_path") or "")
        send("result", data)
    except (BrokenPipeError, EOFError):
        pass
    except Exception as exc:
        send("error", failure(exc, stage))
    finally:
        pipe.close()


def isolated(source, folder, opts, progress, cancelled, checkpoint, analyzer=None):
    """Spawn a fresh interpreter. A crash or forced cancellation ends only its task."""
    ctx = mp.get_context("spawn")
    reader, writer = ctx.Pipe()
    proc = ctx.Process(target=_child, args=(writer, source, folder, opts, analyzer))
    cleanup = None
    response = None
    stop_at = None
    deadline = time.monotonic()+opts["_timeout_s"] if opts.get("_timeout_s") else None
    try:
        proc.start()
        writer.close()
        cleanup = _windows_job(proc)
        reader.send_bytes(b"start")
        while True:
            if deadline is not None and time.monotonic()>=deadline:
                raise TimeoutError("Превышено время обработки веб-задачи.")
            if cancelled():
                if stop_at is None:
                    stop_at = time.monotonic() + 1
                    try:
                        reader.send_bytes(b"cancel")
                    except OSError:
                        pass
                if time.monotonic() >= stop_at:
                    raise InterruptedError()
            try:
                if not reader.poll(.075):
                    if proc.exitcode is not None and not reader.poll():
                        break
                    continue
                msg = json.loads(reader.recv_bytes())
            except (OSError, EOFError):
                break
            if stop_at is not None:
                continue
            if msg[0] == "progress":
                progress(*msg[1:])
            elif msg[0] == "checkpoint":
                checkpoint(*msg[1:])
                reader.send_bytes(b"ok")
            elif msg[0] in ("result", "error"):
                response = msg
                break
        proc.join(1 if cancelled() else 5)
        if cancelled():
            raise InterruptedError()
        if proc.exitcode != 0 or response is None:
            code = proc.exitcode
            status = "нет ответа" if code is None else f"{code} (0x{code & 0xffffffff:08X})"
            raise WorkerError(dict(code="worker_exit", exitcode=code, retryable=True,
                                   message=f"Процесс анализа завершился без результата. Код {status}.",
                                   suggested_action="Попробуйте CPU, модель tiny или другой исходный файл."))
        if response[0] == "error":
            raise WorkerError(response[1])
        return response[1]
    finally:
        writer.close()
        reader.close()
        if cleanup:
            cleanup()
        if proc.pid is not None:
            if os.name != "nt":
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            if proc.is_alive():
                proc.kill()
            proc.join()
            proc.close()


class Engine:
    def __init__(self, home=None, analyzer=None, *, isolate=None):
        self.home = Path(home or os.getenv("V2C_HOME") or
                         Path(os.getenv("LOCALAPPDATA", Path.home())) / "Video2Context").resolve()
        self.home.mkdir(parents=True, exist_ok=True)
        self.lockfile = (self.home / "worker.lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self.lockfile.seek(0)
                msvcrt.locking(self.lockfile.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.lockfile.close()
            raise RuntimeError("Закройте другой экземпляр Video2Context.") from exc
        self.analyzer = analyzer
        self.isolate = isolate
        self.cv = threading.Condition()
        self.stop = False
        self.cancel_flag = threading.Event()
        self.queued_since = {}
        self.db = sqlite3.connect(self.home / "queue.sqlite", check_same_thread=False,
                                  isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS jobs(
            id TEXT PRIMARY KEY, request_id TEXT UNIQUE, source TEXT, options TEXT,
            title TEXT, state TEXT, stage TEXT DEFAULT '', completed INTEGER DEFAULT 0,
            total INTEGER, seq INTEGER DEFAULT 0, attempt INTEGER DEFAULT 0,
            error TEXT DEFAULT '', detail TEXT, raw TEXT, edits TEXT);
        CREATE TABLE IF NOT EXISTS request_aliases(
            request_id TEXT PRIMARY KEY, job_id TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS cache(
            key TEXT PRIMARY KEY, data TEXT, checksum TEXT, used REAL);
        PRAGMA user_version=1;
        UPDATE jobs SET state='interrupted',seq=seq+1 WHERE state IN ('running','cancelling');
        """)
        self.thread = threading.Thread(target=self._worker, daemon=True)
        self.thread.start()

    def _row(self, job):
        row = self.db.execute("SELECT * FROM jobs WHERE id=?", (job,)).fetchone()
        if row is None:
            raise KeyError(job)
        return row

    def _update(self, job, **fields):
        changes = ",".join(k + "=?" for k in fields)
        self.db.execute(f"UPDATE jobs SET seq=seq+1,{changes} WHERE id=?", (*fields.values(), job))
        self.cv.notify_all()

    def enqueue(self, source, options=None, request_id=None):
        source = str(source).strip()
        if not source:
            raise ValueError("Укажите источник")
        platform=None
        if "://" not in source:
            source = str(Path(source).expanduser().absolute())
        else:
            from media import public_video_source
            parsed=public_video_source(source)
            if not parsed:
                raise ValueError("Укажите ссылку на один публичный ролик YouTube, TikTok или Instagram Reels.")
            platform,source,_=parsed
        opts = {**DEFAULTS, **(options or {})}
        if not isinstance(opts["tiktok_session"], bool) or (opts["tiktok_session"] and platform!="TikTok"):
            raise ValueError("Локальная сессия предназначена только для TikTok.")
        if opts.get("captions_only") and platform!="YouTube":
            raise ValueError("Режим «Субтитры YouTube» работает только со ссылками YouTube.")
        for k, allowed in CHOICES.items():
            if opts[k] not in allowed:
                raise ValueError(f"Недопустимое значение {k}")
        if opts["start_ms"] < 0 or (opts["end_ms"] and opts["end_ms"] <= opts["start_ms"]):
            raise ValueError("Проверьте начало и конец интервала")
        value = encode(opts)
        with self.cv:
            existing = self.find_request(request_id)
            if existing is not None:
                if existing["source"] != source or encode(existing["options"]) != value:
                    raise ValueError("Конфликт request_id")
                return existing["id"]
            job = uuid.uuid4().hex
            self.db.execute("""INSERT INTO jobs(id,request_id,source,options,title,state)
                            VALUES(?,?,?,?,?,'queued')""",
                            (job, request_id, source, value, Path(source).name or source))
            self.queued_since[job] = time.monotonic()
            self.cv.notify_all()
            return job

    def find_request(self, request_id):
        if request_id is None:
            return None
        with self.cv:
            row = self.db.execute("""SELECT id FROM jobs WHERE request_id=?
                UNION SELECT jobs.id FROM request_aliases JOIN jobs ON jobs.id=request_aliases.job_id
                WHERE request_aliases.request_id=?""", (request_id, request_id)).fetchone()
            return self.get(row["id"]) if row else None

    def alias_request(self, request_id, job):
        if request_id is not None:
            with self.cv:
                self._row(job)
                self.db.execute("INSERT INTO request_aliases VALUES (?,?)", (request_id, job))

    def list(self):
        with self.cv:
            return [dict(row) for row in self.db.execute(
                """SELECT id,request_id,source,title,state,stage,completed,total,seq,attempt,error,detail
                   FROM jobs ORDER BY rowid DESC""")]

    def get(self, job):
        with self.cv:
            row = dict(self._row(job))
            for key in ("raw", "edits"):
                del row[key]
            row["options"] = json.loads(row["options"])
            row["detail"] = json.loads(row["detail"]) if row["detail"] else None
            return row

    def result(self, job, original=False):
        with self.cv:
            row = self._row(job)
            if not row["raw"]:
                raise ValueError("Результат пока недоступен")
            data = json.loads(row["raw"])
            if not original and row["edits"]:
                data["events"] = json.loads(row["edits"])
                data["edited"] = True
            return data

    def save_events(self, job, events):
        with self.cv:
            if self._row(job)["state"] not in DONE:
                raise ValueError("Задание ещё не завершено")
            self._update(job, edits=encode(validate(events)))

    def cancel(self, job):
        with self.cv:
            state = self._row(job)["state"]
            if state == "queued":
                self.queued_since.pop(job, None)
                self._update(job, state="cancelled")
            elif state == "running":
                self.cancel_flag.set()
                self._update(job, state="cancelling")

    def delete(self, job):
        with self.cv:
            row = self._row(job)
            if row["state"] in ("running", "cancelling"):
                self.cancel(job)
                return False
            folder = self.home / "jobs" / job
            if folder.parent.is_symlink() or folder.is_symlink():
                raise ValueError("Unsafe job directory.")
            if folder.exists():
                shutil.rmtree(folder)
            self.db.execute("DELETE FROM cache WHERE json_valid(data) AND json_extract(data,'$.job')=?", (job,))
            with self.db:
                self.db.execute("BEGIN")
                self.db.execute("DELETE FROM request_aliases WHERE job_id=?", (job,))
                self.db.execute("DELETE FROM jobs WHERE id=?", (job,))
            self.queued_since.pop(job, None)
            self.cv.notify_all()
            return True

    def retry(self, job):
        with self.cv:
            row = self._row(job)
            if row["state"] in DONE:
                return self.enqueue(row["source"], json.loads(row["options"]))
            if row["state"] not in ACTIVE:
                self.queued_since[job] = time.monotonic()
                self._update(job, state="queued", stage="", error="", detail=None,
                             completed=0, total=None)
            return job

    def close(self):
        with self.cv:
            if self.stop:
                return
            self.stop = True
            self.cancel_flag.set()
            self.cv.notify_all()
        self.thread.join()
        self.db.close()
        self.lockfile.close()

    def _read(self, key):
        with self.cv:
            row = self.db.execute("SELECT data,checksum FROM cache WHERE key=?", (key,)).fetchone()
            if row:
                if hashlib.sha256(row["data"].encode()).hexdigest() != row["checksum"]:
                    self.db.execute("DELETE FROM cache WHERE key=?", (key,))
                    return None
                self.db.execute("UPDATE cache SET used=? WHERE key=?", (time.time(), key))
                return json.loads(row["data"])

    def _write(self, key, data):
        raw = encode(data)
        with self.cv:
            self.db.execute("INSERT OR REPLACE INTO cache VALUES(?,?,?,?)",
                            (key, raw, hashlib.sha256(raw.encode()).hexdigest(), time.time()))
            self.db.execute("""DELETE FROM cache WHERE key IN
                 (SELECT key FROM (SELECT key,sum(length(CAST(data AS BLOB)))
                  OVER (ORDER BY used DESC, key) AS size FROM cache) WHERE size>268435456)""")

    def _worker(self):
        while True:
            with self.cv:
                if self.stop:
                    return
                row = self.db.execute("SELECT * FROM jobs WHERE state='queued' ORDER BY rowid LIMIT 1").fetchone()
                if not row:
                    self.cv.wait()
                    continue
                job = row["id"]
                self.cancel_flag.clear()
                attempt = row["attempt"] + 1
                self._update(job, state="running", attempt=attempt)
                queued = self.queued_since.pop(job, None)
                queue_wait_ms = None if queued is None else round((time.monotonic()-queued)*1000)
                telemetry.record(job, "state", attempt=attempt, state="running",
                                 duration_ms=queue_wait_ms)
            try:
                result = self._run(row)
                if telemetry.enabled():
                    result["metrics"]["queue_wait_ms"] = queue_wait_ms
                raw = encode(result)
                with self.cv:
                    if not self.cancel_flag.is_set():
                        self._update(job, raw=raw, state=result["state"], title=result["title"],
                                     stage="Готово", completed=1, total=1)
                        if telemetry.enabled():
                            count, partial = self.db.execute("""SELECT count(*),sum(state='partial')
                                FROM jobs WHERE state IN ('completed','partial')""").fetchone()
                            telemetry.record(job, "state", attempt=attempt, state=result["state"],
                                             partial_rate=partial/count if count else None)
                        continue
            except Exception as exc:
                with self.cv:
                    if not self.cancel_flag.is_set():
                        detail = failure(exc, self._row(job)["stage"])
                        self._update(job, state="failed", detail=encode(detail),
                                     error=detail["message"] + " " + detail["suggested_action"])
                        telemetry.record(job, "state", attempt=attempt, state="failed")
                        continue
            with self.cv:
                state = "interrupted" if self.stop else "cancelled"
                self._update(job, state=state)
                telemetry.record(job, "state", attempt=attempt, state=state)

    def _run(self, row):
        job, source, opts = row["id"], row["source"], json.loads(row["options"])
        folder = self.home / "jobs" / job
        folder.mkdir(parents=True, exist_ok=True)
        cancelled = self.cancel_flag.is_set
        started = last_stage = time.monotonic()
        last_write, stage = 0, ""
        timings = {}
        last_progress = started
        progress_value = None
        longest_progress_gap = 0.0

        def finish_stage(now):
            if stage:
                seconds = round(now - last_stage, 4)
                timings[stage] = round(timings.get(stage, 0) + seconds, 4)
                telemetry.record(job, "stage_finished", stage=stage, attempt=row["attempt"]+1,
                                 state="running", duration_ms=round(seconds*1000))

        def progress(name, done, total):
            nonlocal last_write, stage, last_stage
            nonlocal last_progress, progress_value, longest_progress_gap
            if cancelled():
                raise InterruptedError()
            now = time.monotonic()
            value = (name, done, total)
            if value != progress_value:
                longest_progress_gap = max(longest_progress_gap, now-last_progress)
                last_progress = now
                progress_value = value
            if stage != name:
                finish_stage(now)
                stage, last_stage = name, now
            elif now - last_write < .12 and done != total:
                return
            last_write = now
            with self.cv:
                current = self.db.execute("SELECT attempt,state FROM jobs WHERE id=?", (job,)).fetchone()
                if not cancelled() and current["state"] == "running" and current["attempt"] == row["attempt"] + 1:
                    self._update(job, stage=name, completed=done, total=total)

        progress("Подготовка", 0, None)
        analyzer = self.analyzer
        info = versions()
        keys, cached = {}, {}
        data = None
        def restore(record):
            if record is None:
                return None
            previous_job = self.home / "jobs" / record["job"]
            previous = previous_job / "frames"
            frames = folder / "frames"
            with self.cv:
                if previous != frames and not previous_job.is_dir():
                    return None
                if previous != frames and previous.is_dir():
                    frames.mkdir(exist_ok=True)
                    for src in previous.glob("*.jpg"):
                        if cancelled():
                            raise InterruptedError()
                        dest = frames / src.name
                        if not dest.exists():
                            try:
                                os.link(src, dest)
                            except OSError:
                                shutil.copyfile(src, dest)
            return record["payload"]

        if "://" not in source:
            h = hashlib.sha256()
            with open(source, "rb") as stream:
                size = os.fstat(stream.fileno()).st_size
                while chunk := stream.read(1024 * 1024):
                    h.update(chunk)
                    progress("Проверка файла", stream.tell(), size)
            base = [source, h.hexdigest(), info, opts["start_ms"], opts["end_ms"], opts["device"]]
            keys = {
                "speech": digest([base, "speech", opts["language"], opts["model"], opts["mode"] == "detail"]),
                "screen": digest([base, "screen", opts["ocr_lang"], opts["mode"],
                                  opts["vision"], opts.get("vision_model")]),
                "all": digest([base, "all", opts]),
            }
            if not opts.get("refresh"):
                data = restore(self._read(keys["all"]))
                if data is None:
                    for k in ("speech", "screen"):
                        part = self._read(keys[k])
                        if k == "screen":
                            part = restore(part)
                        if part is not None:
                            cached[k] = part.get("payload", part) if isinstance(part, dict) else part

        def checkpoint(name, events):
            if name in ("speech", "screen") and name in keys:
                payload = validate(events, final=False)
                self._write(keys[name], dict(job=job, payload=payload))

        hit = data is not None
        if opts.get("captions_only") and "://" in source and not opts["start_ms"] and not opts["end_ms"]:
            from media import youtube_id
            vid=youtube_id(source)
            if vid and not opts.get("refresh"):
                with self.cv:
                    prior=self.db.execute("""SELECT raw FROM jobs
                        WHERE state IN ('completed','partial') AND raw IS NOT NULL
                        AND json_extract(raw,'$.metrics.video_id')=?
                        AND coalesce(json_extract(raw,'$.options.start_ms'),0)=0
                        AND coalesce(json_extract(raw,'$.options.end_ms'),0)=0
                        AND coalesce(json_extract(raw,'$.metrics.caption_cache'),0)=0
                        ORDER BY rowid DESC LIMIT 1""",(vid,)).fetchone()
                if prior:
                    old=json.loads(prior[0])
                    lang=old['metrics'].get('language') or ''
                    if opts['language']=='auto' or lang.split('-')[0]==opts['language']:
                        data=old
                        data['partial']=False
                        data['metrics']['caption_cache']=True
                        data['warnings'].insert(0,'Сохранённая расшифровка этого ролика. Онлайн-версия не проверялась.')
                        hit=True
        if not hit:
            settings = dict(opts, _cached=cached)
            isolate = self.isolate
            if isolate is None:
                isolate = analyzer is None and ("://" in source or Path(source).suffix.lower() not in (".srt", ".vtt", ".txt"))
            if isolate:
                data = isolated(source, folder, settings, progress, cancelled, checkpoint, analyzer)
            else:
                if analyzer is None:
                    from media import analyze as analyzer
                data = analyzer(source, folder, dict(settings, _checkpoint=checkpoint), progress, cancelled)
            data["events"] = validate(data["events"])
            data["video_path"] = str(data.get("video_path") or "")
            if keys and not data.get("partial") and not cancelled():
                self._write(keys["all"], dict(job=job, payload=data))
        progress("Сохранение", 0, 1)
        data.update(v=1, job_id=job, source=source, options=opts, versions=info,
                    title=data.get("title") or row["title"],
                    state="partial" if data.get("partial") else "completed")
        data.setdefault("warnings", [])
        metrics = data.setdefault("metrics", {})
        if hit:
            metrics["original_counts"] = {}
            for key in ("frames_decoded", "frames_checked", "frames_saved", "ocr_calls",
                        "vision_calls", "asr_calls", "ocr_errors", "ocr_empty", "asr_vad_removed_ms", "asr_empty_segments"):
                if key in metrics:
                    metrics["original_counts"][key] = metrics[key]
                    metrics[key] = 0
        finish_stage(time.monotonic())
        if telemetry.enabled():
            metrics.update(trace_id=job, request_id=job, processing_version=telemetry.PROCESSING_VERSION,
                           stage_count=len(timings),
                           max_no_progress_ms=round(max(longest_progress_gap,
                                                        time.monotonic()-last_progress)*1000))
        metrics.update(cache_hit=hit, cached_stages=sorted(cached),
                    elapsed_s=round(time.monotonic()-started, 4), stage_seconds=timings)
        return data



