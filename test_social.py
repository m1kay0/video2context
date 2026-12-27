"""Offline regression tests for single-video social URL ingestion."""
import io
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from unittest.mock import patch

import media
from engine import Engine


TIKTOK='https://www.tiktok.com/@magerdev/video/7260123456789012345'
REEL='https://www.instagram.com/reel/CAbb2526221/'


def redirect(url,location):
    return HTTPError(url,302,'Found',{'Location':location},io.BytesIO())


class SocialURLTest(unittest.TestCase):
    def test_normalization(self):
        expected = {
            TIKTOK+'?is_from_webapp=1&sender_device=pc': ('TikTok',TIKTOK,False),
            'http://m.tiktok.com/@magerdev/video/7260123456789012345/':('TikTok',TIKTOK,False),
            'https://vm.tiktok.com/ZMxyz123/?t=2':('TikTok','https://vm.tiktok.com/ZMxyz123/',True),
            'https://vt.tiktok.com/ZMxyz123/':('TikTok','https://vt.tiktok.com/ZMxyz123/',True),
            'https://www.tiktok.com/t/ZMxyz123/':('TikTok','https://www.tiktok.com/t/ZMxyz123/',True),
            'http://instagram.com/reel/CAbb2526221/?igsh=id':('Instagram',REEL,False),
            'https://youtu.be/0123456789A?t=2':('YouTube','https://www.youtube.com/watch?v=0123456789A',False),
        }
        for source,target in expected.items():
            with self.subTest(source=source):
                self.assertEqual(media.public_video_source(source),target)

    def test_reject_unsafe_and_nonsingle(self):
        for url in (
            'https://user:pass@www.tiktok.com/@magerdev/video/7260123456789012345',
            'https://www.tiktok.com:443/@magerdev/video/7260123456789012345',
            'https://www.tiktok.com.attacker.test/@magerdev/video/7260123456789012345',
            'https://vm.tiktok.com/ZMxyz123/../redirect',
            'https://www.tiktok.com/@magerdev',
            'https://www.tiktok.com/@magerdev/live',
            'https://instagram.com/',
            'https://instagram.com/p/CAbb2526221/',
            'https://youtube.com/playlist?list=abc',
            'https://youtu.be/invalid',
            'http://127.0.0.1/',
            'file:///path/to/file',
            'https://www.tiktok.com\\@other.test/@magerdev/video/7260123456789012345',
            'https://vm.tik\ntok.com/ZMxyz123/',
        ):
            with self.subTest(url=url):
                self.assertIsNone(media.public_video_source(url))

    def test_short_resolves_single_video_only(self):
        start='https://vm.tiktok.com/ZMxyz123/'
        second='https://www.tiktok.com/t/ZMabc987/'
        with patch.object(media.urllib.request,'build_opener') as build:
            opener=build.return_value
            opener.open.side_effect=[redirect(start,second),redirect(second,TIKTOK+'?tracking=1')]
            self.assertEqual(media._resolve_tiktok_short(start,lambda *a:None),TIKTOK)
            self.assertEqual([x.args[0].full_url for x in opener.open.call_args_list],[start,second])
        for target in ('http://127.0.0.1/private','https://example.test/','https://www.tiktok.com/@magerdev'):
            with patch.object(media.urllib.request,'build_opener') as build:
                opener=build.return_value
                opener.open.side_effect=redirect(start,target)
                with self.assertRaisesRegex(ValueError,'не ведёт'):
                    media._resolve_tiktok_short(start,lambda *a:None)
                self.assertEqual(opener.open.call_count,1)

    def test_short_loop(self):
        start='https://vm.tiktok.com/ZMxyz123/'
        with patch.object(media.urllib.request,'build_opener') as build:
            build.return_value.open.side_effect=redirect(start,start)
            with self.assertRaisesRegex(ValueError,'раскрыть'):
                media._resolve_tiktok_short(start,lambda *a:None)
            self.assertEqual(build.return_value.open.call_count,1)

    def test_queue_validation_and_canonicalization(self):
        blocked=threading.Event()
        def no_network(*args):
            blocked.set()
            raise InterruptedError()
        with tempfile.TemporaryDirectory() as home:
            engine=Engine(home,analyzer=no_network,isolate=False)
            try:
                with self.assertRaises(ValueError):
                    engine.enqueue('https://example.test/video')
                with self.assertRaisesRegex(ValueError,'только со ссылками YouTube'):
                    engine.enqueue(TIKTOK,{'captions_only':True})
                self.assertFalse(blocked.is_set())
                job=engine.enqueue(TIKTOK+'?share=123',request_id='same')
                self.assertEqual(engine.get(job)['source'],TIKTOK)
                self.assertEqual(engine.enqueue(TIKTOK,request_id='same'),job)
            finally:
                engine.close()


class SocialDownloadTest(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder=Path(tmp.name).resolve()
        try:
            import yt_dlp
        except ImportError:
            self.skipTest('yt-dlp unavailable')
        self.ydl=yt_dlp.YoutubeDL

    def test_known_extractor_and_media_path(self):
        for platform,url,video_id in [('TikTok',TIKTOK,TIKTOK.rsplit('/',1)[-1]),('Instagram',REEL,'CAbb2526221')]:
            with self.subTest(platform=platform):
                target=self.folder/'source.mp4'
                target.write_bytes(b'local-fixture')
                def fake(ydl,source,download,ie_key):
                    self.assertEqual(ie_key,platform)
                    self.assertEqual(ydl.params['allowed_extractors'],[platform])
                    self.assertEqual(source,url)
                    self.assertTrue(download)
                    item=dict(id=video_id,title='Example',availability='public',extractor_key=platform,ext='mp4',requested_downloads=[dict(filepath=str(target))])
                    self.assertIsNone(ydl.params['match_filter'](item))
                    return item
                with patch.object(self.ydl,'extract_info',fake):
                    self.assertEqual(media._download(url,self.folder,{},lambda *a:None),(target,'Example'))

    def test_short_uses_resolved_public_video(self):
        short='https://vt.tiktok.com/ZMxyz123/'
        target=self.folder/'source.mp4'
        target.write_bytes(b'local-fixture')
        with patch.object(media,'_resolve_tiktok_short',return_value=TIKTOK) as resolve, patch.object(self.ydl,'extract_info',return_value=dict(id=TIKTOK.rsplit('/',1)[-1],title='Example',ext='mp4',requested_downloads=[dict(filepath=str(target))])) as download:
            self.assertEqual(media._download(short,self.folder,{},lambda *a:None),(target,'Example'))
            self.assertEqual(resolve.call_args.args[0],short)
            download.assert_called_once_with(TIKTOK,download=True,ie_key='TikTok')

    def test_protected_content_is_rejected(self):
        for extra in ({'availability':'private'},{'has_drm':True},{'age_limit':18},{'_type':'playlist'},{'extractor_key':'Generic'},{'id':'9999999999999999999'}):
            with self.subTest(extra=extra):
                item={'id':TIKTOK.rsplit('/',1)[-1],**extra}
                with patch.object(self.ydl,'extract_info',return_value=item),patch.object(media,'_public_vtt') as fallback:
                    with self.assertRaises(RuntimeError):
                        media._download(TIKTOK,self.folder,{},lambda *a:None)
                    fallback.assert_not_called()

    def test_no_youtube_subtitle_fallback_on_social_http_error(self):
        with patch.object(self.ydl,'extract_info',side_effect=RuntimeError('HTTP Error 403: Forbidden')),patch.object(media,'_public_vtt') as fallback, \
                patch.object(media,'_fallback_download',side_effect=media._FallbackUnavailable('offline')):
            with self.assertRaisesRegex(RuntimeError,'TikTok'):
                media._download(TIKTOK,self.folder,{},lambda *a:None)
            fallback.assert_not_called()


class TestLocalTikTokSession(unittest.TestCase):
    def test_session_scoped_to_tiktok_and_in_memory(self):
        import tempfile
        from http.cookiejar import CookieJar
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as root:
            home=Path(root); folder=home/'jobs'/'job';folder.mkdir(parents=True)
            file=home/'tiktok.cookies.txt'
            data='# Netscape HTTP Cookie File\n.tiktok.com\tTRUE\t/\tTRUE\t0\tsessionid\tdummy-session\n.example.com\tTRUE\t/\tTRUE\t0\tsecret\tdummy-other\n.tiktok.com.example.com\tTRUE\t/\tTRUE\t0\tsecret\tdummy-spoof\n'
            file.write_text(data,encoding='utf8')
            ydl=SimpleNamespace(cookiejar=CookieJar())
            media._tiktok_session(ydl,folder)
            self.assertEqual([(c.domain,c.name,c.secure) for c in ydl.cookiejar],[('.tiktok.com','sessionid',True)])
            self.assertEqual(file.read_text(),data)
            file.unlink()
            with self.assertRaisesRegex(RuntimeError,'сессия TikTok отсутствует'):
                media._tiktok_session(ydl,folder)

    def test_session_rejected_for_youtube(self):
        with self.assertRaisesRegex(ValueError,'только для TikTok'):
            media._download('https://youtu.be/0123456789A',Path('.'),{'tiktok_session':True},lambda *a:None)
