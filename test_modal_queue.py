"""Local integration tests using Modal-compatible adapters, no account required."""
from pathlib import Path
import unittest
import tempfile

from budget import Budget
from deploy.modal_queue import RemoteEngine, run_job
from webapp import create_app


class CloudAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.store = {}
        self.spawned = []
        self.polled = {}
        self.engine = RemoteEngine(self.home, self.store, self.spawn, lambda call: self.polled.get(call, 'pending'),
                                   budget=Budget(self.home/'budget.sqlite', daily=20000, monthly=20000, rate=1))
        self.app = create_app(self.home, 'local-test-not-a-secret!', engine=self.engine)
        self.client = self.app.test_client()
        self.headers = {'Origin': 'http://localhost:8080', 'X-V2C': '1'}

    def spawn(self, job):
        self.spawned.append(job)
        return 'call-' + job

    def request(self, method, path, **kwargs):
        extra = kwargs.pop('headers', {})
        return self.client.open(path, method=method, base_url='http://localhost:8080',
                                headers=self.headers | extra, **kwargs)

    def login(self):
        self.assertEqual(self.request('GET', '/api/jobs').status_code, 401)
        self.assertEqual(self.request('POST', '/api/login', json={'password':'local-test-not-a-secret!'}).status_code, 200)
        self.assertTrue(self.request('GET','/api/session').get_json()['authenticated'])

    def test_api_roundtrip_with_real_worker(self):
        self.login()
        uploaded = self.request('POST','/api/uploads', headers={'X-Filename':'lecture.srt'},
                                data=b'1\n00:00:00,000 --> 00:00:02,000\nHello world\n\n2\n00:00:02,500 --> 00:00:04,000\nStudy notes.\n')
        self.assertEqual(uploaded.status_code, 200)
        body = {'upload': uploaded.get_json()['id'], 'request_id': 'cloud-test'}
        queued = self.request('POST','/api/jobs',json=body)
        self.assertEqual(queued.status_code,201)
        job=queued.get_json()['id']
        self.assertRegex(job,r'^[a-f0-9]{32}$')
        self.assertEqual(self.spawned,[job])
        self.assertFalse((self.home/'jobs'/job/'result.json').exists())
        reused=self.request('POST','/api/jobs',json=body)
        self.assertTrue(reused.get_json()['reused'])
        def commit():
            self.assertTrue((self.home/'jobs'/job/'result.json').is_file())
            self.assertEqual(self.store['job:'+job]['state'],'running')
        run_job(self.home,self.store,job,commit=commit)
        self.polled['call-'+job]='done'
        self.assertEqual(self.engine.get(job)['state'],'completed')
        self.assertEqual(self.engine.result(job)['metrics']['execution'],'cloud')
        transcript=self.request('GET',f'/api/jobs/{job}/documents/transcript.txt')
        self.assertEqual(transcript.status_code,200)
        self.assertIn(b'Hello world',transcript.data)
        self.assertEqual(self.request('GET',f'/api/jobs/{job}/export').status_code,200)
        # New web adapter can recover job/results from persisted store and files.
        recovered=RemoteEngine(self.home,self.store,self.spawn,lambda c:'done')
        self.assertEqual(recovered.result(job)['job_id'],job)

    def test_remote_duration_boundary_before_reserve_or_spawn(self):
        from unittest.mock import patch
        from budget import BudgetError
        imports = self.home / 'imports'
        imports.mkdir(exist_ok=True)
        for milliseconds in (2699000, 2700000, 2701000):
            source = imports / f'{milliseconds}.mp4'
            source.touch()
            with self.subTest(duration=milliseconds), patch('media._probe', return_value=(milliseconds, 0, None, 0)):
                if milliseconds > 2700000:
                    with self.assertRaisesRegex(BudgetError, 'remote_duration_invalid'):
                        self.engine.enqueue(str(source))
                else:
                    self.engine.enqueue(str(source))
        self.assertEqual(len(self.spawned), 2)
        self.assertEqual(len(self.engine.list()), 2)

    def test_limits_cancel_and_provider_failure(self):
        self.login()
        ids=[]
        for i in range(5):
            response=self.request('POST','/api/jobs',json={'url':f'https://youtu.be/AAAAAA{i:05d}', 'captions_only':True})
            self.assertEqual(response.status_code,201)
            ids.append(response.get_json()['id'])
        self.assertEqual(self.request('POST','/api/jobs',json={'url':'https://youtu.be/BBBBBBBBBBB'}).status_code,409)
        self.assertEqual(self.request('POST',f'/api/jobs/{ids[0]}/cancel').status_code,200)
        run_job(self.home,self.store,ids[0],commit=lambda:self.fail('cancelled job must not commit'))
        self.assertEqual(self.engine.get(ids[0])['state'],'cancelled')
        self.polled['call-'+ids[1]]='failed'
        self.assertEqual(self.engine.get(ids[1])['state'],'failed')
        self.polled['call-'+ids[2]]='done'
        self.assertEqual(self.engine.get(ids[2])['state'],'failed')

if __name__ == '__main__':
    unittest.main()
