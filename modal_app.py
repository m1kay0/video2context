"""Optional Modal deployment. Never deployed automatically; operator sets budget and secrets."""
import os
from pathlib import Path

import modal

ROOT = Path(__file__).resolve().parent
app = modal.App("video2context-cloud")
home = "/data"
image = (
    modal.Image.from_registry("node:24-bookworm-slim", add_python="3.12")
    .apt_install("ffmpeg", "tesseract-ocr", "tesseract-ocr-rus", "tesseract-ocr-ukr",
                 "tesseract-ocr-pol", "tesseract-ocr-spa", "ca-certificates")
    .pip_install_from_requirements(str(ROOT / "requirements.txt"))
    .pip_install("Flask==3.1.2", "waitress==3.0.2")
    .env({"HF_HOME": "/data/models", "PYTHONDONTWRITEBYTECODE": "1"})
    .add_local_python_source("webapp", "engine", "media", "exporter", "study", "yttext", "deploy")
    .add_local_dir(str(ROOT / "web"), remote_path="/root/web")
)
volume = modal.Volume.from_name("v2c-data", create_if_missing=True)
metadata = modal.Dict.from_name("v2c-jobs", create_if_missing=True)
secret = modal.Secret.from_name("v2c-web", required_keys=[
    "V2C_PASSWORD", "V2C_SESSION_SECRET", "V2C_PUBLIC_ORIGIN"])


@app.function(image=image, volumes={home: volume}, cpu=2, memory=4096,
              max_containers=1, scaledown_window=30, timeout=3000, retries=0)
def process(job):
    from deploy.modal_queue import run_job, update
    try:
        volume.reload()
    except Exception:
        update(metadata, job, state="failed", stage="Хранилище", error="Не удалось открыть облачное хранилище.")
        return
    run_job(home, metadata, job, commit=volume.commit)


def _poll(call_id):
    """Check durable call; transient transport errors do not terminate jobs."""
    try:
        modal.FunctionCall.from_id(call_id).get(timeout=0)
        return "done"
    except Exception as exc:
        # Distinguish the caller-side polling timeout from a worker timeout.
        if type(exc).__name__ in ("FunctionTimeoutError", "InputCancellation",
                                 "InputCancellationError", "OutputExpiredError",
                                 "RemoteError", "ExecutionError", "UserCodeException", "FunctionCallError",
                                 "NotFoundError"):
            return "failed"
        return "pending"


@app.function(image=image, volumes={home: volume}, secrets=[secret], cpu=0.25,
              memory=512, max_containers=1, scaledown_window=15, timeout=150)
@modal.wsgi_app()
def web():
    from flask import request, jsonify
    from webapp import create_app
    from deploy.modal_queue import RemoteEngine

    session_secret = os.environ["V2C_SESSION_SECRET"]
    if len(session_secret) < 32:
        raise ValueError("V2C_SESSION_SECRET must be at least 32 characters.")
    engine = RemoteEngine(home, metadata, lambda job: process.spawn(job).object_id, _poll, refresh=volume.reload)
    api = create_app(home, os.environ["V2C_PASSWORD"], os.environ["V2C_PUBLIC_ORIGIN"], engine=engine)
    api.config["SECRET_KEY"] = session_secret

    # One web container/input at a time: no reload while serving an open file.
    # Only worker-owned directories are written by workers. Web owns imports.
    @api.before_request
    def reload_data():
        if request.path.startswith("/api/jobs") or request.path == "/api/uploads":
            volume.reload()

    @api.after_request
    def persist_upload(response):
        if request.path == "/api/uploads" and 200 <= response.status_code < 300:
            try:
                volume.commit()
            except Exception:
                response = jsonify(error="Не удалось сохранить файл в облаке.")
                response.status_code = 503
        return response

    return api
