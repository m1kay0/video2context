"""Private web API tests using the real queue and synthetic subtitle fixture."""
import io
import json
import tempfile
import time
import unittest
from pathlib import Path
import zipfile

try:
    from webapp import create_app
except ImportError:
    create_app = None

ORIGIN = 'http://localhost:8080'
PASSWORD = 'fixture-password-not-for-use'
HEADERS = {'Origin':ORIGIN,'X-V2C':'1'}


@unittest.skipIf(create_app is None,'Install requirements-web.txt for web integration tests')
class WebTest(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.app=create_app(self.temp.name,PASSWORD,ORIGIN)
        self.addCleanup(self.app.extensions['v2c_engine'].close)
        self.c=self.app.test_client()

    def get(self,path):
        return self.c.get(path,base_url=ORIGIN)

    def post(self,path,body=None,**kwargs):
        return self.c.post(path,base_url=ORIGIN,headers=kwargs.pop('headers',HEADERS),
                           json=body,**kwargs)

    def login(self):
        r=self.post('/api/login',{'password':PASSWORD})
        self.assertEqual(r.status_code,200)
        self.assertIn('HttpOnly',r.headers['Set-Cookie'])
        self.assertIn('SameSite=Strict',r.headers['Set-Cookie'])

    def test_auth_and_origin(self):
        self.assertEqual(self.get('/api/jobs').status_code,401)
        self.assertEqual(self.post('/api/login',{'password':PASSWORD},headers={}).status_code,403)
        self.assertEqual(self.post('/api/login',{'password':'wrong'}).status_code,401)
        self.login()
        self.assertEqual(self.get('/api/jobs').status_code,200)
        self.assertEqual(self.post('/api/jobs',{'url':'https://youtu.be/0123456789A'},headers={'Origin':'https://other.invalid','X-V2C':'1'}).status_code,403)
        self.assertEqual(self.c.get('/api/jobs',base_url='http://attacker.invalid').status_code,403)
        self.assertEqual(self.get('/../engine.py').status_code,404)
        self.post('/api/logout',{})
        self.assertEqual(self.get('/api/jobs').status_code,401)

    def test_upload_and_real_queue_lifecycle(self):
        self.login()
        raw=(Path(__file__).parent/'tests'/'synthetic_13min.srt').read_bytes()
        def upload():
            response=self.c.post('/api/uploads',base_url=ORIGIN,data=raw,
                headers={**HEADERS,'X-Filename':'lecture.srt'})
            self.assertEqual(response.status_code,200)
            return response.json['id']
        token=upload()
        self.assertEqual(upload(),token)
        t=time.monotonic()
        response=self.post('/api/jobs',{'upload':token,'mode':'speech'})
        self.assertEqual(response.status_code,201)
        job=response.json['id']
        # Closing/reopening browser does not cancel server work.
        self.c=self.app.test_client()
        self.login()
        for _ in range(160):
            row=self.get('/api/jobs/'+job).json
            if row['state'] not in ('running','queued','cancelling'):
                break
            time.sleep(.025)
        self.assertEqual(row['state'],'completed',row)
        self.assertEqual(row['title'],'lecture.srt')
        self.assertFalse(row['has_media'])
        self.assertGreaterEqual(row['duration_ms'],12*60*1000)
        self.assertIn('elapsed_s',row['metrics'])
        self.assertNotIn(self.temp.name,str(self.get('/api/jobs').json))
        self.assertEqual(self.get('/api/jobs/'+job+'/documents/notes.md').status_code,200)
        self.assertIn(b'lecture.srt',self.get('/api/jobs/'+job+'/documents/full.md').data)
        self.assertIn('Задача 1'.encode(),self.get('/api/jobs/'+job+'/documents/transcript.txt').data)
        export=self.get('/api/jobs/'+job+'/export')
        with zipfile.ZipFile(io.BytesIO(export.data)) as z:
            self.assertIn('notes.md',z.namelist())
            self.assertIn('resources.json',z.namelist())
            metrics = json.loads(z.read('report.json'))['metrics']
            if 'trace_id' in metrics:
                self.assertEqual(metrics['trace_id'], job)
                self.assertEqual(metrics['stage_count'], len(metrics['stage_seconds']))
                self.assertGreaterEqual(metrics['queue_wait_ms'], 0)
                self.assertGreaterEqual(metrics['max_no_progress_ms'], 0)
        self.assertEqual(self.get('/api/jobs/'+job+'/media').status_code,404)
        self.assertEqual(self.get('/api/jobs/'+job+'/frames').json,[])
        repeated=self.post('/api/jobs',{'upload':token,'mode':'speech'})
        self.assertEqual(repeated.json,{'id':job,'reused':True})
        self.assertEqual(len(self.get('/api/jobs').json),1)
        refreshed=self.post('/api/jobs',{'upload':token,'mode':'speech','refresh':True})
        self.assertEqual(refreshed.status_code,201)
        self.assertNotEqual(refreshed.json['id'],job)
        for _ in range(160):
            row=self.get('/api/jobs/'+refreshed.json['id']).json
            if row['state'] not in ('running','queued','cancelling'):
                break
            time.sleep(.025)
        self.assertEqual(row['state'],'completed')
        self.assertFalse(row['metrics']['cache_hit'])
        self.assertLess(time.monotonic()-t,10)

    def test_video_frames_and_media_delivery(self):
        import importlib.util
        if not importlib.util.find_spec('av'):
            self.skipTest('PyAV required for real frame decoding')
        self.check_video_delivery(require_ocr=False)

    def test_video_with_real_ocr(self):
        import importlib.util
        from media import _tesseract

        if not importlib.util.find_spec('av'):
            self.skipTest('PyAV required for real frame decoding')
        try:
            _tesseract('en')
        except FileNotFoundError:
            self.skipTest('No OCR executable in the Windows checkout or on PATH')
        self.check_video_delivery(require_ocr=True)

    def check_video_delivery(self, *, require_ocr):
        self.login()
        raw=(Path(__file__).parent/'tests'/'number.mp4').read_bytes()
        response=self.c.post('/api/uploads',base_url=ORIGIN,data=raw,
                             headers={**HEADERS,'X-Filename':'number.mp4'})
        self.assertEqual(response.status_code,200)
        job=self.post('/api/jobs',{'upload':response.json['id'],'ocr_lang':'en'}).json['id']
        for _ in range(400):
            row=self.get('/api/jobs/'+job).json
            if row['state'] not in ('running','queued','cancelling'):
                break
            time.sleep(.025)
        self.assertIn(row['state'],('completed','partial'),row)
        self.assertTrue(row['has_media'])
        self.assertGreater(row['metrics']['frames_saved'],0)
        if require_ocr:
            self.assertGreater(row['metrics']['ocr_calls'], 0)
            self.assertEqual(row['metrics'].get('ocr_errors', 0), 0)
        elif not row['metrics'].get('ocr_calls'):
            self.assertEqual(row['state'], 'partial')
        frames=self.get('/api/jobs/'+job+'/frames').json
        self.assertTrue(frames)
        with self.get('/api/jobs/'+job+'/frames/'+str(frames[0])) as r:
            self.assertEqual(r.status_code,200)
            self.assertTrue(r.data.startswith(b'\xff\xd8'))
        with self.c.get('/api/jobs/'+job+'/media',base_url=ORIGIN,
                        headers={'Range':'bytes=0-31'}) as media:
            self.assertEqual(media.status_code,206)
            self.assertEqual(media.data,raw[:32])
        print('Synthetic 4 second visual-only sample: %.3f s; %d OCR calls' %
              (row['metrics']['elapsed_s'],row['metrics'].get('ocr_calls', 0)))

    def test_reject_arbitrary_server_paths_and_options(self):
        self.login()
        for body in [
            {'upload':'../../etc/passwd'},
            {'url':'http://127.0.0.1:8000/admin'},
            {'url':'https://youtu.be/0123456789A','tiktok_session':True},
            {'url':'https://youtu.be/0123456789A','_timeout_s':0},
            {'url':'https://youtu.be/0123456789A','refresh':'yes'},
        ]:
            self.assertEqual(self.post('/api/jobs',body).status_code,400,body)
        self.assertEqual(self.get('/api/jobs/../../etc/passwd').status_code,404)
        self.assertEqual(self.get('/api/jobs').json,[])

    def test_pwa_assets(self):
        for f in ('','manifest.webmanifest','app.js','style.css','sw.js','icon-192.png','icon-512.png'):
            with self.get('/'+f) as response:
                self.assertEqual(response.status_code,200,f)

    def test_unsupported_provider_is_rejected_before_enqueue(self):
        self.post('/api/login', {'password': PASSWORD})
        response = self.post('/api/jobs', {'provider': 'unknown', 'url': 'https://youtu.be/0123456789A'})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(response.json['code'], 'provider_not_configured')
        self.assertEqual(self.app.extensions['v2c_engine'].list(), [])

    def test_delete_queued_upload_and_repeat(self):
        self.login()
        upload = self.c.post('/api/uploads', base_url=ORIGIN, data=b'fixture text',
                             headers={**HEADERS, 'X-Filename': 'fixture.txt'})
        path = Path(self.temp.name)/'imports'/upload.json['id']
        engine = self.app.extensions['v2c_engine']
        with engine.cv:
            job = engine.enqueue(path)
            route = '/api/jobs/' + job
            self.assertEqual(self.c.delete(route, base_url=ORIGIN).status_code, 403)
            response = self.c.delete(route, base_url=ORIGIN, headers=HEADERS)
            self.assertEqual(response.status_code, 200)
            self.assertTrue(response.json['deleted'])
            self.assertFalse(path.exists())
            self.assertEqual(self.c.delete(route, base_url=ORIGIN, headers=HEADERS).status_code, 404)

    def test_upload_quota_when_statfs_unavailable(self):
        from unittest.mock import patch
        self.login()
        with patch('webapp.shutil.disk_usage', side_effect=OSError):
            response = self.c.post('/api/uploads', base_url=ORIGIN, data=b'fixture',
                                   headers={**HEADERS, 'X-Filename': 'fixture.txt'})
        self.assertEqual(response.status_code, 200)
        with patch('webapp.shutil.disk_usage') as disk:
            disk.return_value.free = 0
            response = self.c.post('/api/uploads', base_url=ORIGIN, data=b'other fixture',
                                   headers={**HEADERS, 'X-Filename': 'fixture.txt'})
        self.assertEqual(response.status_code, 409)
        self.assertFalse(list((Path(self.temp.name)/'imports').glob('*.part')))

    def test_https_required_for_remote_and_secure_cookie(self):
        with self.assertRaises(ValueError):
            create_app(self.temp.name,PASSWORD,'http://example.test')
        other=create_app(self.temp.name,PASSWORD,'https://video.example.test',
                         engine=self.app.extensions['v2c_engine'], session_secret='test-only'*4)
        response=other.test_client().post('/api/login',base_url='https://video.example.test',
              headers={'Origin':'https://video.example.test','X-V2C':'1'},json={'password':PASSWORD})
        self.assertEqual(response.status_code,200)
        self.assertIn('Secure',response.headers['Set-Cookie'])
        self.assertIn('HttpOnly',response.headers['Set-Cookie'])
        self.assertIn('SameSite=Strict',response.headers['Set-Cookie'])
        self.assertNotIn('test-only', response.get_data(as_text=True))
        self.assertIn('Strict-Transport-Security',response.headers)
