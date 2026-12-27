"""Private, single-user web service. One persistent engine per data directory."""
from __future__ import annotations

import hashlib
import hmac
import io
import json
import math
import os
from pathlib import Path
import re
import secrets
import shutil
import threading
import time
import zipfile

from flask import Flask, abort, jsonify, request, send_file, session
from engine import Engine, ACTIVE, DONE, DEFAULTS
from media import public_video_source
import exporter
from config import load_web_config, validate_web_config
import telemetry
from budget import BudgetError
from web_contract import LOCAL_DURATION_MS as MAX_DURATION, MAX_UPLOAD
import logging

ROOT = Path(__file__).resolve().parent
MEDIA = {'.mp4', '.webm', '.mov', '.mkv', '.wav', '.mp3', '.m4a', '.avi', '.flac', '.ogg'}
FORMATS = MEDIA | {'.txt', '.srt', '.vtt'}
UPLOAD_ID = re.compile(r'[a-f0-9]{64}\.[a-z0-9]{2,5}')
JOB_ID = re.compile(r'[a-f0-9]{32}')
MAX_JOBS = 5


def create_app(home, password, origin='http://localhost:8080', *, engine=None, session_secret=None,
               clock=time.time):
    parsed = validate_web_config(password, origin, session_secret)
    home = Path(home).resolve()
    home.mkdir(parents=True, exist_ok=True)
    imports = home / 'imports'
    imports.mkdir(exist_ok=True)
    storage_limit = int(os.getenv("V2C_STORAGE_BYTES", str(4 * 1024**3)))
    if storage_limit <= 0:
        raise ValueError("V2C_STORAGE_BYTES must be positive.")
    retention_hours = float(os.getenv("V2C_RETENTION_HOURS", "0"))
    if not math.isfinite(retention_hours) or retention_hours < 0:
        raise ValueError("V2C_RETENTION_HOURS must be a nonnegative finite number.")
    engine = engine if engine is not None else Engine(home)
    app = Flask(__name__, static_folder=None)
    app.config.update(SECRET_KEY=session_secret or secrets.token_hex(32), SESSION_COOKIE_NAME='v2c_session',
                      SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE='Strict',
                      SESSION_COOKIE_SECURE=parsed.scheme=='https', MAX_CONTENT_LENGTH=MAX_UPLOAD)
    app.extensions['v2c_engine'] = engine
    lock = threading.RLock()
    failed = []
    allowed_assets = {'style.css','app.js','manifest.webmanifest','sw.js','icon-192.png','icon-512.png'}

    @app.before_request
    def guard():
        if request.host.lower() != parsed.netloc.lower():
            abort(403)
        if request.method not in ('GET','HEAD'):
            if request.headers.get('Origin') != origin or request.headers.get('X-V2C') != '1':
                abort(403)
        if request.path.startswith('/api/') and request.path not in ('/api/session','/api/login'):
            if not session.get('authenticated'):
                abort(401)

    @app.after_request
    def headers(response):
        response.headers['Cache-Control'] = 'no-store'
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'no-referrer'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Content-Security-Policy'] = ("default-src 'self'; object-src 'none'; "
            "frame-ancestors 'none'; base-uri 'none'; form-action 'self'; img-src 'self' data:; "
            "media-src 'self'; style-src 'self'; script-src 'self'; connect-src 'self'; worker-src 'self'")
        if parsed.scheme=='https':
            response.headers['Strict-Transport-Security']='max-age=31536000'
        return response

    @app.errorhandler(400)
    @app.errorhandler(401)
    @app.errorhandler(403)
    @app.errorhandler(404)
    @app.errorhandler(409)
    @app.errorhandler(413)
    @app.errorhandler(429)
    def error(exc):
        return jsonify(error=exc.description), exc.code

    @app.get('/')
    def index():
        return send_file(ROOT/'web'/'index.html')

    @app.get('/<asset>')
    def asset(asset):
        if asset not in allowed_assets:
            abort(404)
        return send_file(ROOT/'web'/asset)

    @app.get('/api/session')
    def status():
        return jsonify(authenticated=bool(session.get('authenticated')), version=telemetry.PROCESSING_VERSION, backend_connected=True, max_upload_bytes=MAX_UPLOAD)

    @app.post('/api/login')
    def login():
        if request.content_length is None or request.content_length > 4096:
            abort(400)
        p = request.get_json(silent=True) or {}
        value = p.get('password','') if isinstance(p,dict) else ''
        with lock:
            now=time.monotonic()
            failed[:] = [t for t in failed if now-t<60]
            if len(failed)>=5:
                abort(429, 'Слишком много попыток. Подождите минуту.')
            if not isinstance(value,str) or not hmac.compare_digest(value.encode(),password.encode()):
                failed.append(now)
                abort(401,'Неверный пароль.')
            failed.clear()
            session.clear()
            session['authenticated']=True
        return jsonify(ok=True)

    @app.post('/api/logout')
    def logout():
        session.clear()
        return jsonify(ok=True)

    def json_body():
        if request.content_length is None or request.content_length > 32768:
            abort(413)
        body=request.get_json(silent=True)
        if not isinstance(body,dict):
            abort(400,'Ожидается JSON-объект.')
        return body

    def uploaded(token):
        if not isinstance(token,str) or not UPLOAD_ID.fullmatch(token):
            abort(400,'Некорректный идентификатор файла.')
        path=imports/token
        if not path.is_file() or path.is_symlink() or path.suffix not in FORMATS:
            abort(404,'Файл не найден.')
        return path

    def label(source):
        path=Path(source)
        if path.parent==imports and UPLOAD_ID.fullmatch(path.name):
            meta=path.with_name(path.name+'.name')
            if meta.is_file():
                return meta.read_text(encoding='utf8')[:200]
            return 'Загруженный файл '+path.suffix
        return source if '://' in source else 'Загруженный файл'

    @app.post('/api/uploads')
    def upload():
        name=(request.headers.get('X-Filename') or '').strip()
        # Browser transmits UTF-8 filenames as a percent-encoded header.
        from urllib.parse import unquote
        name=unquote(name).replace('\\','/').rsplit('/',1)[-1]
        name=''.join(c for c in name if ord(c)>=32 and ord(c)!=127)[:200]
        ext=Path(name).suffix.lower()
        n=request.content_length
        if n is not None and n > MAX_UPLOAD:
            abort(413)
        if ext not in FORMATS or not n:
            abort(400,'Выберите видео, аудио или текст до 95 MiB.')
        with lock:
            used = sum(p.stat().st_size for p in home.rglob("*")
                       if not p.is_symlink() and p.is_file())
            if used + n > storage_limit:
                return jsonify(code="storage_quota_exceeded", error="Storage quota exceeded."), 409
            try:
                free = shutil.disk_usage(home).free
            except OSError:
                free = None  # The independently checked application quota still applies.
            if free is not None and free < n+512*1024**2:
                abort(409,'Недостаточно места на сервере.')
            tmp=imports/(secrets.token_hex(16)+'.part')
            digest=hashlib.sha256()
            try:
                with tmp.open('xb') as f:
                    remaining=n
                    while remaining:
                        chunk=request.stream.read(min(1024**2,remaining))
                        if not chunk:
                            abort(400,'Загрузка прервана.')
                        digest.update(chunk)
                        f.write(chunk)
                        remaining-=len(chunk)
                token=digest.hexdigest()+ext
                dest=imports/token
                if not dest.exists():
                    tmp.replace(dest)
                    dest.with_name(token+'.name').write_text(name,encoding='utf8')
                return jsonify(id=token,name=label(str(dest)))
            finally:
                tmp.unlink(missing_ok=True)

    def safe_job(job):
        if not JOB_ID.fullmatch(job):
            abort(404)
        try:
            return engine.get(job)
        except KeyError:
            abort(404)

    def job_info(row):
        message = ""
        code = None
        retryable = None
        if row["state"] in {"failed", "interrupted"}:
            detail = row.get("detail") or {}
            if isinstance(detail, str):
                detail = json.loads(detail)
            code = detail.get("code") or row.get("failure_code") or row["state"]
            retryable = detail.get("retryable", code not in {"provider_quota", "provider_forbidden"})
            message = {
                "provider_quota": "Квота облачного обработчика исчерпана. Проверьте лимиты.",
                "provider_forbidden": "Облачный обработчик отклонил запрос. Проверьте доступ.",
                "provider_timeout": "Обработка превысила лимит. Попробуйте более короткое видео.",
                "timeout": "Обработка превысила лимит. Попробуйте более короткое видео.",
                "model_missing": "Модель распознавания не установлена. Проверьте локальные веса.",
                "source_forbidden": "Источник отклонил запрос. Используйте разрешённый локальный файл.",
                "source_restricted": "Доступ к источнику ограничен. Используйте разрешённый локальный файл.",
                "source_unavailable": "Ролик недоступен. Проверьте ссылку или используйте локальный файл.",
                "source_rate_limited": "Источник ограничил число запросов. Повторите позже.",
                "interrupted": "Обработка прервана. Задачу можно отправить повторно.",
                "missing": "Источник или компонент отсутствует. Проверьте файл и конфигурацию.",
                "disk": "Недостаточно места для обработки. Освободите место и повторите.",
            }.get(code, "Не удалось обработать источник. Проверьте формат и попробуйте другой файл.")
        return {k:row[k] for k in ('id','state','stage','completed','total','seq','attempt')} | {
            'title': label(row['source']) if '://' not in row['source'] else row['title'],
            'source':label(row['source']), 'error': message, 'error_code': code, 'retryable': retryable,
            'suggested_action': message if code else None,
        }

    @app.get('/api/jobs')
    def jobs():
        return jsonify([job_info(row) for row in engine.list()])

    @app.post('/api/jobs')
    def submit():
        p=json_body()
        if p.get('provider', 'local') != 'local':
            return jsonify(code='provider_not_configured', error='Provider is not configured.'), 400
        if set(p)-{'url','upload','mode','model','language','ocr_lang','captions_only','refresh','request_id','provider'}:
            abort(400,'Неизвестный параметр.')
        if bool(p.get('url'))==bool(p.get('upload')):
            abort(400,'Укажите одну ссылку или один загруженный файл.')
        if p.get('upload'):
            source=str(uploaded(p['upload']))
            platform=None
        else:
            parsed_source=public_video_source(p.get('url'))
            if not parsed_source:
                abort(400,'Поддерживаются отдельные публичные YouTube, TikTok и Instagram Reels.')
            platform,source,_=parsed_source
        mode=p.get('mode','balanced')
        model=p.get('model','base')
        lang=p.get('language','auto')
        ocr=p.get('ocr_lang','ru')
        caps=p.get('captions_only',False)
        refresh=p.get('refresh',False)
        rid=p.get('request_id')
        if (mode not in ('speech','balanced','detail') or model not in ('tiny','base','small')
                or lang not in ('auto','ru','en','uk','pl','es') or ocr not in ('ru','en','uk','pl','es')
                or type(caps) is not bool or type(refresh) is not bool
                or (caps and platform!='YouTube') or (rid is not None and
                    (not isinstance(rid,str) or not re.fullmatch(r'[a-zA-Z0-9-]{1,64}',rid)))):
            abort(400,'Некорректные параметры обработки.')
        opts={**DEFAULTS,'mode':'speech' if caps else mode,'model':model,'language':lang,
              'ocr_lang':ocr,'allow_download':True,'captions_only':caps,'refresh':refresh,
              '_max_duration_ms':getattr(engine, 'max_duration_ms', MAX_DURATION),'_max_download_bytes':MAX_UPLOAD,'_timeout_s':45*60}
        with lock:
            rows=engine.list()
            existing = engine.find_request(rid)
            if existing is not None:
                if (existing["source"] != source or
                        any(existing["options"].get(k) != v for k,v in opts.items() if k != "refresh") or
                        (refresh and not existing["options"].get("refresh"))):
                    return jsonify(code="request_conflict", error="Параметры запроса изменились."), 409
                response = jsonify(id=existing["id"], reused=True)
                response.headers["X-Request-ID"] = existing["id"]
                return response
            if not refresh:
                for row in rows:
                    if row['source']==source and row['state'] in (ACTIVE|{'completed'}):
                        old=engine.get(row['id'])['options']
                        if all(old.get(k)==v for k,v in opts.items() if k!='refresh'):
                            engine.alias_request(rid, row["id"])
                            response = jsonify(id=row["id"], reused=True)
                            response.headers["X-Request-ID"] = row["id"]
                            return response
            if sum(row['state'] in ACTIVE for row in rows)>=MAX_JOBS:
                abort(409,'Очередь заполнена.')
            try:
                job = engine.enqueue(source, opts, rid)
                request_id = job
                telemetry.record(job, "submitted", request_id=request_id)
                response = jsonify(id=job, reused=False)
                response.headers["X-Request-ID"] = request_id
                return response, 201
            except BudgetError as exc:
                messages = {
                    "budget_not_configured": "Бюджет облачной обработки не настроен.",
                    "price_unknown": "Цена облачной обработки не подтверждена.",
                    "budget_exceeded": "Лимит облачной обработки исчерпан.",
                    "budget_storage_unavailable": "Хранилище бюджета недоступно. Повторите позже.",
                    "budget_overrun": "Фактические расходы превысили резерв. Проверьте бюджет.",
                    "remote_duration_unknown": "Загрузите файл для проверки длительности или выберите публичные субтитры YouTube.",
                    "remote_duration_invalid": "Длительность не определена или больше 45 минут.",
                }
                return jsonify(code=exc.code, error=messages.get(exc.code, "Облачная задача недоступна.")), 409
            except ValueError as exc:
                abort(400,str(exc))

    def delete_job(job, row):
        if not engine.delete(job):
            return False
        source = Path(row["source"])
        if (source.parent == imports and UPLOAD_ID.fullmatch(source.name)
                and not imports.is_symlink()
                and not any(item["source"] == row["source"] for item in engine.list())):
            source.unlink(missing_ok=True)
            source.with_name(source.name + ".name").unlink(missing_ok=True)
        return True

    next_cleanup = float("-inf")

    def expire_jobs():
        nonlocal next_cleanup
        if retention_hours <= 0:
            return
        with lock:
            now = clock()
            if now < next_cleanup:
                return
            next_cleanup = now + 300
            if hasattr(engine, "refresh"):
                engine.refresh()
            for row in engine.list():
                folder = home / "jobs" / row["id"]
                if (JOB_ID.fullmatch(row["id"]) and row["state"] not in ACTIVE
                        and not folder.parent.is_symlink() and not folder.is_symlink()
                        and folder.is_dir() and folder.stat().st_mtime < now - retention_hours*3600):
                    try:
                        delete_job(row["id"], row)
                    except (OSError, ValueError):
                        logging.getLogger(__name__).warning("Retention could not remove job %s", row["id"])

    app.extensions["v2c_expire_jobs"] = expire_jobs

    @app.before_request
    def expire_on_authenticated_request():
        if session.get("authenticated"):
            expire_jobs()

    @app.delete('/api/jobs/<job>')
    def remove_job(job):
        with lock:
            try:
                deleted = delete_job(job, safe_job(job))
            except (OSError, ValueError):
                abort(409, "Не удалось удалить данные. Повторите после завершения чтения файлов.")
        return jsonify(deleted=deleted), 200 if deleted else 202

    @app.get('/api/jobs/<job>')
    def details(job):
        row=safe_job(job)
        msg=job_info(row)
        if hasattr(engine, "billing"):
            msg["billing"] = engine.billing(job)
        if row['state'] in DONE:
            result=engine.result(job)
            metrics=result.get('metrics',{})
            msg.update(duration_ms=result['duration_ms'],warnings=result.get('warnings',[]),
                       metrics=metrics, has_media=bool(result.get('video_path')),
                       documents=['notes.md','transcript.txt','resources.md','full.md','report.json'])
        return jsonify(msg)

    @app.post('/api/jobs/<job>/usage')
    def reconcile_usage(job):
        with lock:
            row = safe_job(job)
            body = json_body()
            seconds = body.get("billed_seconds")
            if set(body) != {"billed_seconds"} or type(seconds) not in (int, float) or not 0 <= seconds <= 86400:
                abort(400, "Укажите только billed_seconds: число от 0 до 86400.")
            reconcile = getattr(engine, "reconcile_usage", None)
            if row["state"] in ACTIVE or reconcile is None:
                abort(409, "Сверка доступна только для завершившейся облачной задачи.")
            try:
                return jsonify(reconcile(job, {"billed_seconds": seconds}))
            except ValueError:
                abort(409, "Не удалось сверить расходы для этой задачи.")

    @app.post('/api/jobs/<job>/cancel')
    def cancel(job):
        safe_job(job)
        engine.cancel(job)
        return jsonify(ok=True)

    def completed(job):
        row=safe_job(job)
        if row['state'] not in DONE:
            abort(409,'Обработка ещё не завершена.')
        result=engine.result(job)
        if '://' not in row['source']:
            result.update(source=label(row['source']),title=label(row['source']))
        return result

    @app.get('/api/jobs/<job>/documents/<name>')
    def document(job,name):
        files=exporter.render(completed(job))
        if name not in files:
            abort(404)
        return app.response_class(files[name],mimetype='text/plain')

    @app.get('/api/jobs/<job>/export')
    def export(job):
        files=exporter.render(completed(job))
        archive=io.BytesIO()
        with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED) as z:
            for name,text in files.items():
                z.writestr(name,text)
        archive.seek(0)
        return send_file(archive,mimetype='application/zip',as_attachment=True,
                         download_name=f'Video2Context-{job[:8]}.zip')

    @app.get('/api/jobs/<job>/media')
    def video(job):
        r=completed(job)
        value=r.get('video_path')
        if not value:
            abort(404)
        path=Path(value).resolve()
        if (not path.is_file() or path.suffix.lower() not in MEDIA or
                not (path.is_relative_to(imports) or path.is_relative_to(home/'jobs'))):
            abort(404)
        return send_file(path,conditional=True)

    @app.get('/api/jobs/<job>/frames')
    def frames(job):
        completed(job)
        folder=home/'jobs'/job/'frames'
        return jsonify(sorted(int(p.stem) for p in folder.glob('*.jpg') if p.stem.isdigit())[:1000])

    @app.get('/api/jobs/<job>/frames/<int:ms>')
    def frame(job,ms):
        completed(job)
        path=home/'jobs'/job/'frames'/f'{ms}.jpg'
        if not path.is_file() or path.is_symlink():
            abort(404)
        return send_file(path,mimetype='image/jpeg')

    return app


if __name__=='__main__':
    from waitress import serve
    home=os.environ.get('V2C_HOME','./web-data')
    password, origin, session_secret = load_web_config(os.environ)
    telemetry.configure()
    app=create_app(home, password, origin, session_secret=session_secret)
    cleanup_stop = threading.Event()

    def maintain():
        while not cleanup_stop.is_set():
            app.extensions["v2c_expire_jobs"]()
            cleanup_stop.wait(300)

    maintenance = threading.Thread(target=maintain, daemon=True)
    maintenance.start()
    try:
        serve(app,host=os.environ.get('V2C_BIND','127.0.0.1'),
              port=int(os.environ.get('V2C_PORT','8080')),threads=6,
              max_request_body_size=MAX_UPLOAD, expose_tracebacks=False)
    finally:
        cleanup_stop.set()
        maintenance.join()
        app.extensions['v2c_engine'].close()
