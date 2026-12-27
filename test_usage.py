"""Offline billing contract tests."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from av.error import InvalidDataError
from budget import Budget, BudgetError
from deploy.bootstrap_modal import budget_payload
from deploy.modal_queue import RemoteEngine, poll_call
from engine import failure
from webapp import create_app

ORIGIN = "http://localhost:8080"
HEADERS = {"Origin": ORIGIN, "X-V2C": "1"}
PASSWORD = "fixture-test-password"


class UsageTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        home = Path(temp.name)
        self.store = {}
        self.commits = []
        self.observation = {"state": "pending", "elapsed_s": 12}
        self.budget = Budget(home/"budget.sqlite", daily=100000, monthly=100000, rate=1)
        self.engine = RemoteEngine(home, self.store, lambda job: job, lambda _: self.observation,
                                   budget=self.budget, publish_budget=lambda:self.commits.append(True))
        self.job = self.engine.enqueue("https://youtu.be/AAAAAA00000", {"captions_only": True})
        self.client = create_app(home, PASSWORD, engine=self.engine).test_client()
        self.route = f"/api/jobs/{self.job}/usage"

    def post(self, path, body, headers=HEADERS):
        return self.client.post(path, base_url=ORIGIN, headers=headers, json=body)

    def test_owner_usage_and_correction(self):
        self.assertEqual(self.post(self.route, {"billed_seconds": 2}).status_code, 401)
        self.post("/api/login", {"password": PASSWORD})
        for headers in ({}, {"Origin": ORIGIN}, {"X-V2C": "1"}):
            self.assertEqual(self.post(self.route, {"billed_seconds": 2}, headers).status_code, 403)
        self.assertEqual(self.post(self.route, {"billed_seconds": 2}).status_code, 409)
        self.assertEqual(self.post("/api/jobs/" + "f"*32 + "/usage", {"billed_seconds": 2}).status_code, 404)
        for value in (True, "1", float("nan"), float("inf"), -1, 86401, None):
            with self.subTest(value=value):
                self.assertEqual(self.post(self.route, {"billed_seconds": value}).status_code, 400)
        self.assertEqual(self.post(self.route, {"billed_seconds": 0, "extra": 0}).status_code, 400)
        self.engine.cancel(self.job)
        self.assertEqual(self.engine.get(self.job)["stage"], "\u041e\u0442\u043c\u0435\u043d\u0435\u043d\u043e")
        self.assertEqual(self.engine.billing(self.job)["billing_state"], "estimated")
        commits = len(self.commits)
        for usage in (2, 3001):
            response = self.post(self.route, {"billed_seconds": usage})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json["cost_actual_micro"], usage)
            self.assertEqual(response.json["cost_variance_micro"], usage-3000)
        self.assertEqual(len(self.commits), commits + 2)
        with self.assertRaisesRegex(BudgetError, "budget_overrun"):
            self.budget.reserve("new", 1)

    def test_poll_usage_is_never_inferred_from_elapsed_time(self):
        for observation, expected in (({"state": "done", "elapsed_s": 4}, None),
                                      ({"state": "done", "billed_seconds": 4}, 4)):
            with self.subTest(observation=observation):
                self.observation = {"state": "pending"}
                job = self.engine.enqueue("https://youtu.be/AAAAAA00000", {"captions_only": True})
                self.observation = observation
                self.engine.get(job)
                metrics = self.engine.billing(job)
                self.assertEqual(metrics["cost_actual_micro"], expected)
                self.assertEqual(metrics["billing_state"], "estimated" if expected is None else "reconciled")

    def test_local_engine_does_not_accept_usage(self):
        with tempfile.TemporaryDirectory() as home:
            local = create_app(home, PASSWORD)
            engine = local.extensions["v2c_engine"]
            try:
                source = Path(home)/"fixture.txt"
                source.write_text("0:00 Reference", encoding="utf-8")
                with engine.cv:
                    job = engine.enqueue(source)
                    engine.cancel(job)
                    client = local.test_client()
                    client.post("/api/login", base_url=ORIGIN, headers=HEADERS, json={"password": PASSWORD})
                    response = client.post(f"/api/jobs/{job}/usage", base_url=ORIGIN,
                                           headers=HEADERS, json={"billed_seconds": 0})
                    self.assertEqual(response.status_code, 409)
            finally:
                engine.close()

    def test_running_cancel_is_persisted_and_storage_error_is_readable(self):
        self.store["job:" + self.job]["state"] = "running"
        self.engine.cancel(self.job)
        self.assertEqual(self.store["job:" + self.job]["state"], "cancelling")
        self.post("/api/login", {"password": PASSWORD})
        with patch.object(self.engine, "enqueue", side_effect=BudgetError("budget_storage_unavailable")):
            response = self.post("/api/jobs", {
                "url": "https://youtu.be/AAAAAA00000", "captions_only": True, "refresh": True,
            })
        self.assertEqual(response.status_code, 409)
        self.assertRegex(response.json["error"], r"[\u0400-\u04ff]")
        self.assertNotRegex(response.json["error"], r"\?{2,}")


class PollAndBootstrapTest(unittest.TestCase):
    def test_poll_normalizes_outcomes(self):
        self.assertEqual(poll_call(lambda: {"elapsed_s": 4}), {"state": "done"})
        for name, code, expected in (
            ("FunctionTimeoutError", None, "timeout"), ("InputCancellation", None, "cancelled"),
            ("Error", 429, "quota"), ("Error", 403, "forbidden"), ("Error", None, "pending"),
        ):
            exc = type(name, (Exception,), {})()
            exc.status_code = code
            def get():
                raise exc
            self.assertEqual(poll_call(get), {"state": expected})

    def test_bootstrap_budget_values_and_failure_redaction(self):
        env = dict(V2C_DAILY_MICRO="10", V2C_MONTHLY_MICRO="100", V2C_MICRO_PER_SECOND="2")
        self.assertEqual(budget_payload(env), env)
        for key in env:
            for value in ("", "0", "-1", "1.5"):
                with self.assertRaisesRegex(ValueError, key):
                    budget_payload(env | {key: value})
        for directory in ("root", "opt", "var", "usr"):
            error = failure(InvalidDataError(1, f"'/{directory}/private.mkv'"), "import")
            self.assertNotIn("private.mkv", error["message"])
            self.assertFalse(error["retryable"])
            self.assertRegex(error["suggested_action"], r"[\u0400-\u04ff]")
            self.assertNotRegex(error["suggested_action"], r"\?{2,}")
        root = Path(__file__).parent
        for path in ("engine.py", "webapp.py", "deploy/modal_queue.py"):
            self.assertNotRegex((root/path).read_text(encoding="utf-8"), r"\?{2,}")
