import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import bench


def event(start, end, text, **kw):
    return {"start_ms": start, "end_ms": end, "kind": "screen_text", "text": text, **kw}


class BenchmarkTests(unittest.TestCase):
    def test_duplicates_and_errors(self):
        gt = [event(0, 1000, "hello world"), event(1000, 2000, "goodbye")]
        pred = [event(0, 1000, "HELLO   WORLD"), event(100, 1200, "hello world"), event(1000, 1200, "goodbye")]
        r = bench.event_metrics(gt, pred, .8, .5)
        self.assertEqual((r["tp"], r["fn"], r["fp"]), (1, 1, 2))
        self.assertEqual(r["boundary_start_1s"]["tp"], 2)
        self.assertEqual(r["matched_start_error"]["max_ms"], 0)

    def test_maximum_matching(self):
        gt = [event(0, 1000, "state"), event(1000, 2000, "state")]
        pred = [event(0, 2000, "state"), event(0, 1000, "state")]
        self.assertEqual(bench.match(gt, pred), [(0, 1), (1, 0)])

    def test_unavailable_metrics(self):
        self.assertIsNone(bench.event_metrics([], [], .8, .5))
        r = bench.performance({}, 60000)
        self.assertIsNone(r["ocr_calls_per_video_min"])
        self.assertIsNone(bench.prf(0, 0, 0)["f1"])

    def test_exact_metrics_and_cli(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)
            gt = event(0, 1000, "$ pip install pytest\nhttps://github.com/PyTest-dev/pytest/tree/main?q=1", commands=["pip install pytest"], urls=["https://github.com/PyTest-dev/pytest/tree/main?q=1"])
            (path / "truth.json").write_text(json.dumps({"clips": {"test": {"events": [gt], "duration_ms": 60000}}}))
            pred = {**gt, "id": "e1", "text": "$ pip install pytest\nhttps://github.com/PyTest-dev/pytest/tree/main?q=1"}
            (path / "events.jsonl").write_text(json.dumps(pred))
            (path / "report.json").write_text(json.dumps({"duration_ms": 60000, "metrics": {"elapsed_s": 12, "ocr_calls": 4}, "full_tokens": 33, "approximate": True}))
            (path / "resources.json").write_text(json.dumps({"resources": [{"url": "https://github.com/pytest-dev/pytest"}]}))
            command = [sys.executable, str(Path(bench.__file__)), "--ground-truth", str(path / "truth.json"), "--run-dir", str(path), "--clip", "test"]
            result = json.loads(subprocess.check_output(command))["runs"][0]
            self.assertEqual(result["commands_exact"]["f1"], 1)
            self.assertEqual(result["urls_exact_text"]["f1"], 1)
            self.assertEqual(result["urls_canonical_resources"]["f1"], 1)
            self.assertEqual(result["performance"]["elapsed_s_per_video_min"], 12)
            self.assertEqual(result["tokens"]["reported"]["full_tokens"], 33)

    def test_invalid_gt(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "truth.json"
            path.write_text(json.dumps([event(15, 5, "x")]))
            with self.assertRaises(ValueError):
                bench.ground_truth(path, None)


if __name__ == "__main__":
    unittest.main()
