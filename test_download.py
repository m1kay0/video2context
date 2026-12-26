"""Offline regression tests. No browser profile or network required."""
import os
import contextlib
import io
import json
import shutil
import subprocess
import tempfile
import time
import unittest
from email.utils import formatdate
from http.cookiejar import CookieJar
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import app
import cli
import engine
import exporter
import media
from diagnostics import clean, classify_download_error, MediaDownloadError

URL='https://youtu.be/0123456789A'
SECRET='UNIQUE_TEST_783a'
BOT="ERROR: [youtube] Jj38nE3Va9Y: Sign in to confirm you're not a bot. Use --cookies-from-browser or --cookies for the authentication..."
LEAK=' Cookie: SID='+SECRET+' https://user:'+SECRET+'@example.org/?sig='+SECRET
HEADER='# Netscape HTTP Cookie File\n'

def fail_in_child(source,folder,opts,tick,cancelled):
    tick('download',0,None)
    raise classify_download_error(RuntimeError(BOT+LEAK),'YouTube')

class Download(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.folder=self.root/'jobs'/'one'
        self.folder.mkdir(parents=True)

    def test_classification(self):
        for message,code in [(BOT,'bot_check'),('login required','auth_required'),
                ('HTTP 403','http_403'),('no video formats','format_unavailable'),
                ('HTTP Error 429','rate_limited'),('Timeout','transient_network'),
                ('DNS failed','transient_network'),('HTTP 503','transient_network'),
                ('DPAPI','cookie_decrypt_failed'),('DRM','drm'),('Private video','private'),
                ('members-only','members_only'),('age-restricted','age_restricted'),
                ('geo-restricted','geo_restricted'),('no space left','disk_space'),
                ('No supported JavaScript runtime','js_runtime_missing'),
                ('yt-dlp-ejs missing','ejs_missing'),('unknown failure','unknown')]:
            e=classify_download_error(message,'YouTube')
            self.assertEqual(e.code,code,message)
            self.assertEqual(e.retryable,code in ('transient_network','rate_limited'))
        for msg in ('challenge','Unable to extract data','rehydration'):
            self.assertEqual(classify_download_error(msg,'TikTok').code,'tiktok_challenge')

    def test_retry_after(self):
        for header,delay,calls in [('3',3,3),(formatdate(1005,usegmt=True),5,3),
                                    ('60',60,1),(None,None,3)]:
            err=RuntimeError('HTTP 429')
            err.headers={'Retry-After':header}
            with patch('media._download_once',side_effect=err) as once, patch('time.sleep') as wait, \
                    patch('time.time',return_value=1000), self.assertRaises(MediaDownloadError) as cm:
                media._download(URL,self.folder,{},lambda *a:None)
            self.assertEqual(once.call_count,calls)
            self.assertEqual(wait.call_count,calls-1)
            self.assertEqual(cm.exception.retry_after,delay)
            for i,call in enumerate(wait.call_args_list):
                self.assertGreaterEqual(call.args[0],delay or 2**i)
        with patch('media._download_once',side_effect=[TimeoutError(),1]) as once,patch('time.sleep'):
            self.assertEqual(media._download(URL,self.folder,{},lambda *a:None),1)

    def test_extractor_no_auto_retry(self):
        import yt_dlp
        advice=set()
        for message,code in [(BOT,'bot_check'),('HTTP 403','http_403'),('No formats','format_unavailable')]:
            with patch.object(yt_dlp.YoutubeDL,'extract_info',side_effect=RuntimeError(message+LEAK)) as extract, \
                    patch('media._public_vtt') as fallback,patch('media._load_session') as session, \
                    self.assertRaises(MediaDownloadError) as cm:
                media._download(URL,self.folder,{},lambda *a:None)
            extract.assert_called_once()
            fallback.assert_not_called()
            session.assert_not_called()
            e=cm.exception
            self.assertFalse(e.retryable)
            self.assertEqual(e.code,code)
            self.assertNotIn(SECRET,str(e))
            advice.add(e.hint)
            if code=='bot_check':
                self.assertIn('не от бота',e.message)
                self.assertEqual(e.actions,['session','captions','local'])
        self.assertEqual(len(advice),3)

    def test_sessions(self):
        for platform in media.PLATFORMS:
            file=self.root/(platform.lower()+'.cookies.txt')
            jar=CookieJar()
            ydl=SimpleNamespace(cookiejar=jar)
            for body,code in [(None,'cookies_missing'),('','cookies_invalid'),
                    (HEADER+'bad'+SECRET,'cookies_invalid'),('x'*1048577,'cookies_invalid'),
                    (HEADER+'.youtube.com.fake.org\tTRUE\t/\tTRUE\t0\tSID\t'+SECRET,'cookies_invalid')]:
                if body is not None:
                    file.write_text(body)
                with self.assertRaises(MediaDownloadError) as cm:
                    media._load_session(ydl,self.folder,platform)
                self.assertEqual(cm.exception.code,code)
                self.assertNotIn(SECRET,str(cm.exception))
                self.assertFalse(list(jar))
            domain='.'+platform.lower()+'.com'
            line=domain+'\tTRUE\t/\tTRUE\t0\tSID\t'+SECRET+'\n'
            file.write_bytes((HEADER+'#HttpOnly_'+line+line.replace(domain,domain+'.evil.com')).encode())
            before=file.read_bytes()
            media._load_session(ydl,self.folder,platform)
            self.assertEqual([(c.domain,c.value) for c in jar],[(domain,SECRET)])
            self.assertEqual(file.read_bytes(),before)

    def test_session_before_extract(self):
        import yt_dlp
        for platform,url,caps in [('youtube',URL,False),('youtube',URL,True),
                                   ('instagram','https://www.instagram.com/reel/xyz/',False)]:
            f=self.root/(platform+'.cookies.txt')
            f.write_text(HEADER+'.'+platform+'.com\tTRUE\t/\tTRUE\t0\tSID\t'+SECRET)
            before=f.read_bytes()
            seen=[]
            def fake(ydl,*args,**kwargs):
                seen.append([c.value for c in ydl.cookiejar if c.name=='SID'])
                self.assertEqual(ydl.params['retries'],0)
                self.assertEqual(ydl.params['extractor_retries'],0)
                raise RuntimeError(BOT+LEAK)
            with patch.object(yt_dlp.YoutubeDL,'extract_info',fake),self.assertRaises(MediaDownloadError):
                media._download(url,self.folder,{platform+'_session':True,'captions_only':caps},lambda *a:None)
            self.assertEqual(seen,[[SECRET]])
            self.assertEqual(f.read_bytes(),before)

    def test_spawn_cli_and_job_list(self):
        e=engine.Engine(self.root,fail_in_child,isolate=True)
        self.addCleanup(e.close)
        for key,url in [('youtube_session','https://instagram.com/reel/abc/'),('instagram_session',URL)]:
            with self.assertRaises(ValueError):
                e.enqueue(url,{key:True})
        job=e.enqueue(URL+'?token='+SECRET,{'mode':'detail'})
        deadline=time.monotonic()+15
        while e.get(job)['state'] in engine.ACTIVE and time.monotonic()<deadline:
            time.sleep(.05)
        row=e.get(job)
        d=row['detail']
        self.assertEqual(d,e.list()[0]['detail'])
        self.assertEqual((d['code'],d['stage'],d['retryable']),('bot_check','download',False))
        self.assertEqual(d['hint'],d['suggested_action'])
        self.assertEqual(row['options']['mode'],'detail')
        self.assertNotIn(SECRET,json.dumps(row))
        stderr=io.StringIO()
        with patch('cli.Engine') as fake,contextlib.redirect_stderr(stderr):
            service=fake.return_value
            service.enqueue.return_value=job
            service.get.return_value=row
            self.assertEqual(cli.main(['run',URL,'--mode','detail','--youtube-session']),1)
            service.retry.assert_not_called()
            self.assertTrue(service.enqueue.call_args.args[1]['youtube_session'])
        self.assertIn('bot_check',stderr.getvalue())
        self.assertIn('--captions-only',stderr.getvalue())
        self.assertNotIn(SECRET,stderr.getvalue())
        if shutil.which('node'):
            js=Path('ui/app.js').read_text(encoding='utf8')
            script=js[js.index('function failureView'):js.index('function restoreForm')]
            script+='console.log(JSON.stringify(failureView('+json.dumps(row)+')))'
            view=json.loads(subprocess.check_output(['node','-e',script]))
            self.assertEqual((view['retry'],view['session'],view['captions'],view['mode']),(False,True,True,'detail'))
            self.assertNotIn(SECRET,view['text'])

    @unittest.skipUnless(os.name=='nt','Windows desktop')
    def test_studio(self):
        compiler=Path(os.environ['SystemRoot'])/'Microsoft.NET/Framework64/v4.0.30319/csc.exe'
        exe=self.root/'check.exe'
        subprocess.run([str(compiler),'/nologo','/codepage:65001','/main:StudioCheck',
                        '/out:'+str(exe),'/r:System.IO.Compression.dll','/r:System.IO.Compression.FileSystem.dll',
                        '/r:System.Web.Extensions.dll',str(Path('pack/Studio.cs')),str(Path('pack/Launcher.cs')),str(Path('tests/StudioCheck.cs'))],check=True)
        detail=engine.failure(classify_download_error(BOT+LEAK,'YouTube'),'download')
        path=self.root/'detail.json'
        path.write_text(json.dumps(detail,ensure_ascii=False),encoding='utf8')
        subprocess.run([str(exe),str(self.root),str(path)],check=True,timeout=15)

    def test_redaction(self):
        bad=[LEAK,'Authorization: Bearer '+SECRET,'.youtube.com\tTRUE\t/\tTRUE\t0\tSID\t'+SECRET,
             'https://u:'+SECRET+'@example.org/path','Cookie: abc='+SECRET,
             'https://example.net/?foo='+SECRET]+[k+'='+SECRET for k in ('token','sig','signature','expire','key','auth','cookie')]
        for x in bad:
            self.assertNotIn(SECRET,clean(x))
            self.assertNotIn(SECRET,str(engine.failure(RuntimeError(x),'download')))
            self.assertNotIn(SECRET,media._failure(Exception(x)))
        with patch.object(app,'HOME',self.root):
            app.trace(LEAK,RuntimeError(LEAK))
        self.assertNotIn(SECRET,(self.root/'startup.log').read_text())
        files=exporter.render(dict(source=URL+'?key='+SECRET,state='partial',events=[],
                             errors=bad,warnings=bad,options={'token':SECRET},metrics={'cookies':SECRET}))
        self.assertNotIn(SECRET,str(files))
        self.assertEqual(json.loads(files['report.json'])['source'],URL)

    def test_component_check(self):
        v={'yt-dlp':'2026.6.9'}
        self.assertEqual(media.component_problem(v),'version_too_old')
        v['yt-dlp']='2026.12.12'
        self.assertEqual(media.component_problem(v),'ejs_missing')
        v['yt-dlp-ejs']='0.9.0'
        self.assertEqual(media.component_problem(v),'js_runtime_missing')
        v['node']='24.0.0'
        self.assertIsNone(media.component_problem(v))
