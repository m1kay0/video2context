import ast
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from budget import Budget
from deploy.modal_queue import RemoteEngine, WEB_TIMEOUT, WORKER_TIMEOUT, JOB_TIMEOUT
from deploy.reference_video import render
from web_contract import LOCAL_DURATION_MS


class ReleaseContractTest(unittest.TestCase):
    def test_modal_configuration_is_static_and_bounded(self):
        module = ast.parse(Path("modal_app.py").read_text(encoding="utf-8"))
        args = {}
        for node in module.body:
            if isinstance(node, ast.FunctionDef) and node.name in {"process", "web"}:
                decorator = next(item for item in node.decorator_list if isinstance(item, ast.Call)
                                 and isinstance(item.func, ast.Attribute) and item.func.attr == "function")
                args[node.name] = {argument.arg: argument.value for argument in decorator.keywords}
        self.assertEqual(args["process"]["max_containers"].value, 1)
        self.assertEqual(args["process"]["retries"].value, 0)
        self.assertEqual(args["process"]["timeout"].id, "WORKER_TIMEOUT")
        self.assertEqual(args["web"]["timeout"].id, "WEB_TIMEOUT")
        self.assertEqual((WEB_TIMEOUT, JOB_TIMEOUT, WORKER_TIMEOUT), (150, 2700, 3000))
        self.assertEqual(LOCAL_DURATION_MS, 3600000)

    def test_budget_is_reserved_before_provider_and_usage_is_reconciled(self):
        with tempfile.TemporaryDirectory() as home:
            budget = Budget(Path(home)/"budget.sqlite", daily=10000, monthly=10000, rate=1)
            store = {}
            reserved = []

            def spawn(job):
                reserved.append(budget.metrics(job)["cost_reserved_micro"])
                self.assertEqual(store["job:" + job]["state"], "queued")
                return "fake-call"

            remote = RemoteEngine(home, store, spawn, lambda _: {
                "state": "timeout", "billed_seconds": 19.25
            }, budget=budget)
            job = remote.enqueue("https://youtu.be/AAAAAA00000", {"captions_only": True})
            with self.assertLogs("video2context.telemetry") as logs:
                self.assertEqual(remote.get(job)["failure_code"], "provider_timeout")
            self.assertEqual(reserved, [WORKER_TIMEOUT])
            self.assertEqual(budget.metrics(job)["cost_reserved_micro"], 0)
            self.assertEqual(budget.metrics(job)["billed_seconds"], 19.25)
            self.assertEqual(budget.metrics(job)["cost_actual_micro"], 20)
            self.assertNotIn("youtu", logs.output[0])
            self.assertNotIn("fake-call", logs.output[0])

    def test_visual_fixture_is_exact_length_and_repeatable(self):
        import av
        paths = (Path("C:/Windows/Fonts/arial.ttf"), Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"))
        font = next((p for p in paths if p.is_file()), None)
        if font is None:
            self.skipTest("Cyrillic system font required to render the synthetic frame fixture")
        with tempfile.TemporaryDirectory() as root:
            with patch.dict("os.environ", {"HF_HUB_OFFLINE": "1"}):
                p, first = render(Path(root)/"first", font)
                _, second = render(Path(root)/"second", font)
            self.assertEqual(first["sha256"], second["sha256"])
            self.assertFalse(first["speech_supplied"])
            with av.open(str(p)) as clip:
                self.assertEqual(clip.duration, 25 * av.time_base)
                self.assertEqual({source.type for source in clip.streams}, {"audio", "video"})
