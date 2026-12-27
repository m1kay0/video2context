"""Offline recovery, provider failure and billing simulations."""
import csv
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from budget import Budget, BudgetError
from deploy.acceptance import main as acceptance
from deploy.modal_queue import RemoteEngine, provider_error_status, run_job


class RemoteFailureTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.store = {}
        self.spawns = []
        self.now = 100000
        self.observation = "pending"
        self.budget = Budget(self.root/"budget.sqlite", daily=100000, monthly=100000, rate=2)
        self.engine = self.adapter()
        self.source = "https://youtu.be/AAAAAA00000"

    def adapter(self):
        return RemoteEngine(self.root, self.store, self.spawn, lambda _: self.observation,
                            budget=self.budget, clock=lambda: self.now)

    def spawn(self, job):
        self.spawns.append(job)
        return job

    def enqueue(self, request_id=None):
        return self.engine.enqueue(self.source, {"captions_only": True}, request_id)

    def test_denial_and_repeat_never_spawn_twice(self):
        job = self.enqueue("repeat")
        self.assertEqual(self.enqueue("repeat"), job)
        with self.assertRaisesRegex(BudgetError, "remote_duration_unknown"):
            self.engine.enqueue(self.source)
        self.budget.rate = None
        with self.assertRaisesRegex(BudgetError, "price_unknown"):
            self.enqueue()
        self.assertEqual(self.spawns, [job])

    def test_pre_dispatch_crash_releases_orphan_and_terminal_restart_keeps_estimate(self):
        self.budget.reserve("0" * 32, 3000)
        charged = self.enqueue()
        self.store["job:" + charged]["state"] = "interrupted"
        self.adapter().recover_reservations()
        self.assertEqual(self.budget.metrics("0"*32)["cost_actual_micro"], 0)
        self.assertEqual(self.budget.metrics(charged)["cost_reserved_micro"], 0)
        self.assertEqual(self.budget.metrics(charged)["billing_state"], "estimated")
        self.assertEqual(self.spawns, [charged])

    def test_provider_outcomes_and_transport(self):
        cases = [
            (type("FunctionTimeoutError", (Exception,), {})(), "timeout", "failed"),
            (type("InputCancellation", (Exception,), {})(), "cancelled", "cancelled"),
            (ConnectionError(), "pending", "queued"),
        ]
        for code in (403, 429):
            exc = RuntimeError()
            exc.status_code = code
            cases.append((exc, "forbidden" if code == 403 else "quota", "failed"))
        for exc, classification, state in cases:
            with self.subTest(classification=classification, error=type(exc).__name__):
                self.observation = "pending"
                job = self.enqueue()
                self.observation = provider_error_status(exc)
                self.assertEqual(self.observation, classification)
                self.assertEqual(self.engine.get(job)["state"], state)
                reservation = self.budget.metrics(job)
                self.assertEqual(reservation["billing_state"], "reserved" if state == "queued" else "estimated")

    def test_worker_deadline_and_late_report(self):
        job = self.enqueue()
        row = self.store["job:" + job]
        row.update(state="running", attempt=1, started_at=self.now)
        for minutes in (44, 46, 50):
            self.now = row["started_at"] + minutes*60
            self.assertEqual(self.engine.get(job)["state"], "running")
        self.now += 1
        self.assertEqual(self.engine.get(job)["state"], "interrupted")
        self.assertEqual(self.budget.metrics(job)["cost_reserved_micro"], 0)
        report = self.engine.reconcile_usage(job, {"billed_seconds": 26.125})
        self.assertEqual(report["billed_seconds"], 26.125)
        self.assertEqual(report["cost_actual_micro"], 53)
        self.assertLess(report["cost_variance_micro"], 0)

    def test_cancellation_before_spawn_worker_entry(self):
        job = self.enqueue()
        self.engine.cancel(job)
        run_job(self.root, self.store, job, commit=lambda: self.fail("unexpected commit"),
                runner=lambda *args: self.fail("unexpected analysis"))
        self.assertEqual(self.engine.get(job)["state"], "cancelled")
        self.assertEqual(self.budget.metrics(job)["cost_reserved_micro"], 0)

    def test_transport_failure_from_spawn_keeps_conservative_charge(self):
        def lose_response(job):
            raise ConnectionError("simulated uncertain provider response")
        self.engine.spawn = lose_response
        job = self.enqueue()
        self.assertEqual(self.engine.get(job)["state"], "failed")
        self.assertEqual(self.budget.metrics(job)["billing_state"], "estimated")
        self.assertEqual(self.budget.metrics(job)["cost_reserved_micro"], 0)
        self.engine.spawn = self.spawn
        self.assertNotEqual(self.enqueue(), job)

    def test_budget_publish_error_stops_before_provider_call(self):
        def fail_commit():
            raise OSError("simulated failed budget persistence")
        self.engine.publish_budget = fail_commit
        with self.assertRaisesRegex(BudgetError, "budget_storage_unavailable"):
            self.enqueue()
        self.assertEqual(self.spawns, [])
        self.assertEqual(self.budget.outstanding(), [])


class AcceptanceDryRunTests(unittest.TestCase):
    def test_validates_inputs_without_network_or_mutation(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            clip = root/"clip.mp4"
            clip.write_bytes(b"fixture")
            runs = root/"runs.csv"
            with runs.open("w", newline="") as file:
                csv.writer(file).writerow(["run_id", "revision", "outcome", "started_at_utc"])
            before = runs.read_bytes()
            args = ["https://example.test", str(clip), str(runs), "--revision", "a"*40,
                    "--output", str(root/"result.zip"), "--dry-run"]
            with patch("deploy.acceptance.requests.Session") as network:
                acceptance(args)
                network.assert_not_called()
            self.assertEqual(runs.read_bytes(), before)
            self.assertFalse((root/"result.zip").exists())
