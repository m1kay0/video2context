import json
import os
import unittest
from unittest.mock import patch

from config import load_web_config
import telemetry


class OfflineConfigTest(unittest.TestCase):
    def test_local_default_and_hosted_required_fields(self):
        env = {
            "V2C_PASSWORD": "test-password-only",
            "V2C_PUBLIC_ORIGIN": "https://example.test",
            "V2C_SESSION_SECRET": "test-only" * 4,
        }
        self.assertEqual(load_web_config({"V2C_PASSWORD": env["V2C_PASSWORD"]})[1],
                         "http://localhost:8080")
        for key in env:
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, key):
                load_web_config({k: v for k, v in env.items() if k != key}, hosted=True)
        for key in ("V2C_PASSWORD", "V2C_SESSION_SECRET"):
            with self.subTest(weak=key), self.assertRaisesRegex(ValueError, key):
                load_web_config(env | {key: "weak-test-value"}, hosted=True)


class OfflineTelemetryTest(unittest.TestCase):
    def test_stage_labels_are_allowlisted_and_cost_is_unknown(self):
        with patch.dict(os.environ, {"V2C_TELEMETRY": "on"}):
            with self.assertLogs("video2context.telemetry") as logs:
                telemetry.record("job", "stage_finished", stage="private transcript", duration_ms=25)
        record = json.loads(logs.records[0].getMessage())
        self.assertEqual(record["stage"], "other")
        self.assertNotIn("private transcript", logs.output[0])
        self.assertEqual(record["duration_ms"], 25)
        self.assertIsNone(record["cost_micro"])

    def test_off_switch(self):
        with patch.dict(os.environ, {"V2C_TELEMETRY": "off"}):
            with self.assertNoLogs("video2context.telemetry"):
                telemetry.record("job", "submitted")
