"""Structured, content-free job telemetry."""
import json
import logging
import os

from web_contract import VERSION as PROCESSING_VERSION
_LOG = logging.getLogger("video2context.telemetry")
_STAGES = {
    "import": "import", "download": "download", "subtitles": "subtitles",
    "audio": "audio", "asr": "asr", "screen": "screen",
    "Подготовка": "prepare", "Проверка файла": "verify_file", "Сохранение": "save",
    "Проверка ссылки TikTok": "resolve_source",
    "Объединение видео и звука": "merge_streams",
    "Проверка публичных субтитров YouTube": "subtitles_check",
    "Загрузка субтитров YouTube": "subtitles_download",
}


def configure():
    if not _LOG.handlers:
        _LOG.addHandler(logging.StreamHandler())
    _LOG.setLevel(logging.INFO)


def enabled():
    return os.getenv("V2C_TELEMETRY", "").lower() != "off"


def record(job_id, event, *, request_id=None, stage=None, attempt=None,
           state=None, duration_ms=None, billed_seconds=None, cost_micro=None,
           cost_variance_micro=None, partial_rate=None):
    if enabled():
        _LOG.info(json.dumps(dict(
            trace_id=job_id, job_id=job_id, request_id=request_id or job_id, event=event,
            processing_version=PROCESSING_VERSION, attempt=attempt, state=state,
            stage=_STAGES.get(stage, "other") if stage is not None else None,
            duration_ms=duration_ms, billed_seconds=billed_seconds, cost_micro=cost_micro,
            cost_variance_micro=cost_variance_micro, partial_rate=partial_rate,
        )))
