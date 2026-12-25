"""Queue integration tests with an injected deterministic analyzer."""
import sqlite3
import tempfile
import threading
import time
import unittest
from pathlib import Path

from engine import Engine, ACTIVE


def child_analyzer(source, folder, opts, progress, cancelled):
    import os
    events = opts["_cached"].get("speech")
    if events is None:
        events = [dict(id="e1", start_ms=1, end_ms=250, text="100", kind="speech", source="asr")]
        opts["_checkpoint"]("speech", events)
        progress("blocked", 1, None)
        if opts.get("crash"):
            os._exit(37)
        if opts.get("hang"):
            time.sleep(60)
    if opts.get("error"):
        raise PermissionError("test")
    return dict(events=events, duration_ms=500, video_path=source, metrics=dict(pid=os.getpid()))


class QueueTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.file = self.root / "łódź тест 1.srt"
        self.file.write_bytes(b"fixture")
        self.calls = []
        self.entered = threading.Event()
        self.pause = False
        self.open()

    def open(self):
        self.engine = Engine(self.root, self.analyze)
        self.addCleanup(self.engine.close)

    def analyze(self, source, folder, opts, progress, cancelled):
        self.calls.append(set(opts["_cached"]))
        progress("speech", 1, None)
        ev = dict(id="e1", start_ms=1, end_ms=250, text="100", kind="speech", source="asr")
        opts["_checkpoint"]("speech", [ev])
        self.entered.set()
        while self.pause and not cancelled():
            time.sleep(.005)
        if cancelled():
            raise InterruptedError()
        opts["_checkpoint"]("screen", [])
        return dict(events=[ev], duration_ms=500, video_path=source, partial=opts.get("partial"))

    def wait(self, job, state="completed"):
        limit = time.monotonic() + 10
        while time.monotonic() < limit:
            r = self.engine.get(job)
            if r["state"] not in ACTIVE:
                self.assertEqual(r["state"], state, r)
                return job
            time.sleep(.01)
        self.fail("worker timeout")

    def test_import_synthetic_srt(self):
        from exporter import render
        import json
        self.engine.analyzer = None
        path = Path(__file__).with_name("tests") / "synthetic_13min.srt"
        job = self.wait(self.engine.enqueue(path, {}))
        data = self.engine.result(job)
        self.assertEqual(data["duration_ms"], 780000)
        self.assertEqual(len(data["events"]), 78)
        self.assertIn("łódź", data["events"][-1]["text"])
        first = render(data, 4000)
        second = render(data, 800)
        self.assertEqual(first["events.jsonl"], second["events.jsonl"])
        self.assertEqual(json.loads(second["report.json"])["counts"]["speech"], 78)
        self.assertGreater(len(second), len(first))
        repeat = self.wait(self.engine.enqueue(path, {}))
        self.assertTrue(self.engine.result(repeat)["metrics"]["cache_hit"])

    def test_worker_crash_and_retry(self):
        import os
        self.engine.analyzer = child_analyzer
        self.engine.isolate = True
        job = self.wait(self.engine.enqueue(self.file, {"crash":True}), "failed")
        detail = self.engine.get(job)["detail"]
        self.assertEqual(detail["exitcode"], 37)
        self.assertEqual(detail["stage"], "blocked")
        self.wait(self.engine.retry(job))
        metrics = self.engine.result(job)["metrics"]
        self.assertNotEqual(metrics["pid"], os.getpid())
        self.assertEqual(metrics["cached_stages"], ["speech"])
        job = self.wait(self.engine.enqueue(self.file, {"error":True}), "failed")
        self.assertEqual(self.engine.get(job)["detail"]["code"], "access")

    def test_force_cancel(self):
        self.engine.analyzer = child_analyzer
        self.engine.isolate = True
        job = self.engine.enqueue(self.file, {"hang":True})
        limit = time.monotonic() + 6
        while self.engine.get(job)["stage"] != "blocked":
            if time.monotonic() > limit:
                self.fail(str(self.engine.get(job)))
            time.sleep(.02)
        self.engine.cancel(job)
        self.wait(job, "cancelled")
        self.wait(self.engine.retry(job))
        self.assertEqual(self.engine.result(job)["metrics"]["cached_stages"], ["speech"])

    def test_worker_wav(self):
        import wave
        wav = self.root / "тишина.wav"
        with wave.open(str(wav), "wb") as file:
            file.setparams((1, 2, 16000, 0, "NONE", "NONE"))
            file.writeframes(bytes(32000))
        self.engine.analyzer = None
        job = self.engine.enqueue(wav, {"mode":"speech"})
        from importlib.util import find_spec
        self.wait(job, "completed" if find_spec("numpy") else "partial")
        self.assertEqual(self.engine.result(job)["duration_ms"], 1000)

    def test_request_id(self):
        job = self.engine.enqueue(self.file, {}, "req")
        self.assertEqual(self.engine.enqueue(self.file, {}, "req"), job)
        with self.assertRaises(ValueError):
            self.engine.enqueue(self.file, {"model": "small"}, "req")
        self.wait(job)
        self.assertEqual(len(self.engine.list()), 1)

    def test_cancel_resume(self):
        self.pause = True
        job = self.engine.enqueue(self.file, {})
        self.assertTrue(self.entered.wait(5))
        other = self.engine.enqueue(self.file, {})
        self.engine.cancel(other)
        self.wait(other, "cancelled")
        self.engine.cancel(job)
        self.wait(job, "cancelled")
        self.pause = False
        self.wait(self.engine.retry(job))
        self.assertEqual(self.calls, [set(), {"speech"}])
        self.assertEqual(self.engine.get(job)["attempt"], 2)

    def test_cache(self):
        for opts in ({}, {}, {"language":"en"}, {"ocr_lang":"en"}, {"start_ms":1}):
            self.wait(self.engine.enqueue(self.file, opts))
        self.file.write_bytes(b"changed")
        self.wait(self.engine.enqueue(self.file, {}))
        self.assertEqual(self.calls, [set(), {"screen"}, {"speech"}, set(), set()])

    def test_edits_and_recovery(self):
        job = self.wait(self.engine.enqueue(self.file, {}))
        events = self.engine.result(job)["events"]
        events[0]["text"] = "101"
        self.engine.save_events(job, events)
        with self.assertRaises(ValueError):
            self.engine.save_events(job, events * 2)
        b = self.wait(self.engine.enqueue(self.file, {}))
        self.engine.close()
        db = sqlite3.connect(self.root / "queue.sqlite")
        db.execute("UPDATE jobs SET state='running' WHERE id=?", (b,))
        db.commit()
        db.close()
        self.open()
        self.assertEqual(self.engine.get(b)["state"], "interrupted")
        self.assertEqual(self.engine.result(job)["events"][0]["text"], "101")
        self.assertEqual(self.engine.result(job, original=True)["events"][0]["text"], "100")
        self.wait(self.engine.retry(b))
        self.assertEqual(self.engine.result(b)["events"][0]["text"], "100")
        self.assertEqual(len(self.calls), 1)

    def test_failed_partial(self):
        job = self.wait(self.engine.enqueue(self.root / "none", {}), "failed")
        self.assertEqual(self.engine.get(job)["detail"]["code"], "missing")
        self.wait(self.engine.enqueue(self.file, {"partial":True}), "partial")

    def test_exclusive(self):
        with self.assertRaises(RuntimeError):
            Engine(self.root)


if __name__ == "__main__":
    unittest.main()
