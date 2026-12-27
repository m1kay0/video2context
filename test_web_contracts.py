import io
import json
import os
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import zipfile

from engine import Engine
from webapp import create_app
from web_contract import MAX_UPLOAD, VERSION

ORIGIN = "http://localhost:8080"
HEADERS = {"Origin": ORIGIN, "X-V2C": "1"}
PASSWORD = "local-contract-fixture"


class WebLifecycleContracts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.now = 200000
        with patch.dict(os.environ, {"V2C_RETENTION_HOURS": "1"}):
            self.app = create_app(self.root, PASSWORD, clock=lambda: self.now)
        self.engine = self.app.extensions["v2c_engine"]
        self.addCleanup(self.engine.close)
        self.client = self.app.test_client()
        self.assertEqual(self.call("POST", "login", json={"password": PASSWORD}).status_code, 200)

    def call(self, method, route, **kwargs):
        headers = HEADERS | kwargs.pop("headers", {})
        return self.client.open("/api/" + route, method=method, base_url=ORIGIN, headers=headers, **kwargs)

    def upload(self):
        response = self.call("POST", "uploads", data=b"0:01 Local contract fixture", headers={"X-Filename": "fixture.txt"})
        self.assertEqual(response.status_code, 200)
        return response.json["id"]

    def ready(self, job):
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            response = self.call("GET", "jobs/" + job)
            if response.json["state"] not in ("queued", "running", "cancelling"):
                return response.json
            time.sleep(.025)
        self.fail("job did not reach a terminal state")

    def test_completed_cascade_reuse_and_request_conflict(self):
        upload = self.upload()
        initial = self.call("POST", "jobs", json={"upload": upload, "request_id": "first"})
        job = initial.json["id"]
        self.assertEqual(initial.headers["X-Request-ID"], job)
        self.assertEqual(self.ready(job)["state"], "completed")
        route = "jobs/" + job
        with zipfile.ZipFile(io.BytesIO(self.call("GET", route + "/export").data)) as export:
            metrics = json.loads(export.read("report.json"))["metrics"]
        self.assertEqual(metrics["request_id"], initial.headers["X-Request-ID"])
        self.assertEqual(metrics["stage_count"], len(metrics["stage_seconds"]))
        alias = self.call("POST", "jobs", json={"upload": upload, "request_id": "alias"})
        self.assertTrue(alias.json["reused"])
        self.assertEqual(alias.json["id"], job)
        conflict = self.call("POST", "jobs", json={"upload": upload, "request_id": "alias", "mode": "speech"})
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json["code"], "request_conflict")

        sibling = self.call("POST", "jobs", json={"upload": upload, "refresh": True}).json["id"]
        self.assertEqual(self.ready(sibling)["state"], "completed")
        self.assertTrue(self.call("DELETE", route).json["deleted"])
        self.assertFalse((self.root/"jobs"/job).exists())
        self.assertIsNone(self.engine.find_request("alias"))
        self.assertTrue((self.root/"imports"/upload).is_file())
        self.assertEqual(self.call("GET", "jobs/" + sibling + "/export").status_code, 200)
        self.assertEqual(self.call("DELETE", route).status_code, 404)
        self.assertTrue(self.call("DELETE", "jobs/" + sibling).json["deleted"])
        self.assertFalse((self.root/"imports"/upload).exists())

    def test_retention_uses_clock_and_preserves_unexpired_data(self):
        upload = self.upload()
        job = self.call("POST", "jobs", json={"upload": upload}).json["id"]
        self.assertEqual(self.ready(job)["state"], "completed")
        folder = self.root/"jobs"/job
        os.utime(folder, (self.now - 200, self.now - 200))
        self.now += 301
        self.app.extensions["v2c_expire_jobs"]()
        self.assertTrue(folder.exists())
        self.now += 3600
        self.app.extensions["v2c_expire_jobs"]()
        self.assertFalse(folder.exists())
        self.assertIsNone(self.engine.find_request("unused"))
        self.assertEqual(self.call("GET", "jobs/" + job).status_code, 404)

    def test_quota_rejects_before_writing_and_size_boundaries(self):
        self.assertEqual(self.call("GET","session").json["max_upload_bytes"], MAX_UPLOAD)
        with patch("webapp.MAX_UPLOAD", 16):
            self.app.config["MAX_CONTENT_LENGTH"] = 16
            for n, status in ((15,200), (16,200), (17,413)):
                result = self.call("POST", "uploads", data=b"x"*n, headers={"X-Filename": "cap.txt"})
                self.assertEqual(result.status_code, status)
        self.assertFalse(list((self.root/"imports").glob("*.part")))
        with patch.dict(os.environ, {"V2C_STORAGE_BYTES": "5"}):
            other = create_app(self.root/"small", PASSWORD)
        self.addCleanup(other.extensions["v2c_engine"].close)
        client = other.test_client()
        client.post("/api/login", base_url=ORIGIN, headers=HEADERS, json={"password": PASSWORD})
        with patch("webapp.shutil.disk_usage", side_effect=OSError):
            result = client.post("/api/uploads", data=b"beyond quota", base_url=ORIGIN,
                                 headers=HEADERS | {"X-Filename": "quota.txt"})
        self.assertEqual(result.json["code"], "storage_quota_exceeded")
        self.assertEqual(list((self.root/"small"/"imports").iterdir()), [])

    def test_delete_while_running_waits_for_quiescence(self):
        entered = threading.Event()
        release = threading.Event()

        def runner(source, folder, opts, progress, cancelled):
            entered.set()
            release.wait(5)
            if cancelled():
                raise InterruptedError()
            raise AssertionError("deletion must cancel running analysis")

        work = self.root/"running"
        input_dir = work/"imports"
        input_dir.mkdir(parents=True)
        source = input_dir/("a"*64 + ".wav")
        source.write_bytes(b"fixture")
        engine = Engine(work, analyzer=runner, isolate=False)
        self.addCleanup(engine.close)
        self.addCleanup(release.set)
        app = create_app(work, PASSWORD, engine=engine)
        client = app.test_client()
        client.post("/api/login", base_url=ORIGIN, headers=HEADERS, json={"password": PASSWORD})
        job = engine.enqueue(source)
        self.assertTrue(entered.wait(5))
        route = "/api/jobs/" + job
        self.assertEqual(client.delete(route, base_url=ORIGIN, headers=HEADERS).status_code, 202)
        self.assertTrue(source.exists())
        release.set()
        deadline = time.monotonic() + 5
        while engine.get(job)["state"] in ("running", "cancelling") and time.monotonic() < deadline:
            time.sleep(.025)
        self.assertEqual(engine.get(job)["state"], "cancelled")
        self.assertEqual(client.delete(route, base_url=ORIGIN, headers=HEADERS).status_code, 200)
        self.assertFalse(source.exists())

    def test_invalid_media_is_a_safe_terminal_state(self):
        ticket = self.call("POST", "uploads", data=b"not a media stream",
                           headers={"X-Filename": "broken.mp4"})
        job = self.call("POST", "jobs", json={"upload": ticket.json["id"]}).json["id"]
        result = self.ready(job)
        self.assertEqual(result["state"], "failed")
        self.assertEqual(result["error_code"], "invalid_media")
        self.assertNotIn(str(self.root), json.dumps(result))
        self.assertEqual(self.call("GET", "jobs/" + job + "/export").status_code, 409)

    def test_signed_session_expiry_and_reauthentication(self):
        with patch("itsdangerous.timed.TimestampSigner.get_timestamp", return_value=100000):
            self.assertEqual(self.call("POST", "login", json={"password": PASSWORD}).status_code, 200)
        with patch("itsdangerous.timed.TimestampSigner.get_timestamp", return_value=4000000):
            self.assertEqual(self.call("GET", "jobs").status_code, 401)
            self.assertEqual(self.call("POST", "login", json={"password": PASSWORD}).status_code, 200)
            self.assertEqual(self.call("GET", "jobs").status_code, 200)

    def test_release_markers_match_runtime(self):
        root = Path(__file__).parent
        for path in (root/"README.md", root/"docs"/"WEB.md", root/"deploy"/"site_proxy.mjs"):
            self.assertIn(VERSION, path.read_text(encoding="utf-8-sig"))
