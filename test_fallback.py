import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import media


YOUTUBE = 'https://www.youtube.com/watch?v=dQw4w9WgXcQ'
TIKTOK = 'https://www.tiktok.com/@magerdev/video/7260123456789012345'
BASE = 'https://inv.example.test'


def _write(target, data=b'fixture'):
    target.write_bytes(data)
    return len(data)


class FallbackContracts(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)

    def test_public_https_rejects_private_and_downgrade(self):
        for value in ('http://inv.example.test/x', 'https://127.0.0.1/x', 'https://10.0.0.1/x',
                      'https://[::1]/x', 'https://localhost/x', 'https://user@inv.example.test/x',
                      'https://inv.example.test:8443/x', 'ftp://inv.example.test/x', 'notaurl'):
            with self.subTest(value=value):
                self.assertIsNone(media._public_https(value))
        for value in ('https://inv.example.test/x', 'https://inv.example.test:443/x'):
            with self.subTest(value=value):
                self.assertIsNotNone(media._public_https(value))

    def test_format_helpers(self):
        self.assertEqual(media._height({'qualityLabel': '1080p60'}), 1080)
        self.assertEqual(media._height({'resolution': '720p'}), 720)
        self.assertEqual(media._codec_rank({'encoding': 'h264'}), 0)
        self.assertEqual(media._codec_rank({'type': 'video/mp4; codecs="av01.0.05M.08"'}), 2)
        self.assertEqual(media._audio_rank({'encoding': 'aac'}), 0)
        self.assertEqual(media._audio_rank({'encoding': 'opus'}), 1)
        self.assertEqual(media._format_size({'clen': '1234'}, 100), 1234)
        self.assertEqual(media._format_size({'bitrate': 80000}, 10), 100000)
        self.assertIsNone(media._format_size({}, 100))

    def test_invidious_selects_largest_track_that_fits_budget(self):
        info = {
            'videoId': 'dQw4w9WgXcQ', 'title': 'Example', 'lengthSeconds': 60,
            'adaptiveFormats': [
                {'itag': '140', 'type': 'audio/mp4; codecs="mp4a.40.2"', 'encoding': 'aac',
                 'container': 'm4a', 'bitrate': '128000', 'clen': '100', 'url': BASE + '/audio'},
                {'itag': '137', 'type': 'video/mp4; codecs="avc1.640028"', 'encoding': 'h264',
                 'container': 'mp4', 'qualityLabel': '1080p', 'bitrate': '4000000', 'clen': '5000',
                 'url': BASE + '/video-1080'},
                {'itag': '398', 'type': 'video/mp4; codecs="av01.0.05M.08"', 'encoding': 'av01.0.05M.08',
                 'container': 'mp4', 'qualityLabel': '720p', 'bitrate': '800000', 'clen': '400',
                 'url': BASE + '/video-720'},
                {'itag': '134', 'type': 'video/mp4; codecs="avc1.4D401E"', 'encoding': 'h264',
                 'container': 'mp4', 'qualityLabel': '360p', 'bitrate': '500000', 'clen': '300',
                 'url': BASE + '/video-360'},
            ],
        }
        calls = []
        def fake_download(url, target, opt, tick, limit):
            calls.append((url, limit))
            return _write(target, b'x' * (100 if 'audio' in url else 400))
        with patch.object(media, '_fetch_json', return_value=info), \
                patch.object(media, '_download_http', side_effect=fake_download), \
                patch.object(media, '_combine', return_value=self.folder / 'combined.mp4') as combine:
            path, title = media._download_invidious(BASE, 'dQw4w9WgXcQ', self.folder, {'_max_download_bytes': 1000}, lambda *a: None)
        self.assertEqual((path, title), (self.folder / 'combined.mp4', 'Example'))
        self.assertEqual(calls, [(BASE + '/audio', 1000), (BASE + '/video-720', 900)])
        self.assertEqual(combine.call_args.args[0].name, 'fallback.video.mp4')
        self.assertEqual(combine.call_args.args[1].name, 'fallback.audio.m4a')
        self.assertFalse((self.folder / 'fallback.video.mp4').exists())
        self.assertFalse((self.folder / 'fallback.audio.m4a').exists())

    def test_invidious_speech_mode_downloads_audio_only(self):
        info = {
            'videoId': 'dQw4w9WgXcQ', 'title': 'Talk', 'lengthSeconds': 10,
            'adaptiveFormats': [
                {'itag': '140', 'type': 'audio/mp4; codecs="mp4a.40.2"', 'encoding': 'aac',
                 'container': 'm4a', 'bitrate': '128000', 'clen': '100', 'url': BASE + '/audio'},
            ],
        }
        with patch.object(media, '_fetch_json', return_value=info), \
                patch.object(media, '_download_http', side_effect=lambda url, target, *a: _write(target)), \
                patch.object(media, '_combine') as combine:
            path, title = media._download_invidious(BASE, 'dQw4w9WgXcQ', self.folder, {'mode': 'speech'}, lambda *a: None)
        self.assertEqual(title, 'Talk')
        self.assertEqual(path.name, 'fallback.audio.m4a')
        combine.assert_not_called()

    def test_invidious_rejects_foreign_media_url(self):
        info = {
            'videoId': 'dQw4w9WgXcQ', 'title': 'Example', 'lengthSeconds': 10,
            'adaptiveFormats': [
                {'itag': '140', 'type': 'audio/mp4; codecs="mp4a.40.2"', 'encoding': 'aac',
                 'bitrate': '128000', 'clen': '100', 'url': 'https://evil.example.test/audio'},
            ],
        }
        with patch.object(media, '_fetch_json', return_value=info), \
                patch.object(media, '_download_http') as download:
            with self.assertRaises(media._FallbackUnavailable):
                media._download_invidious(BASE, 'dQw4w9WgXcQ', self.folder, {}, lambda *a: None)
            download.assert_not_called()

    def test_invidious_rejects_too_long_and_live(self):
        for extra in ({'liveNow': True}, {'isUpcoming': True}):
            with self.subTest(extra=extra):
                info = {'videoId': 'dQw4w9WgXcQ', 'adaptiveFormats': [], **extra}
                with patch.object(media, '_fetch_json', return_value=info):
                    with self.assertRaises(media.MediaSourceError):
                        media._download_invidious(BASE, 'dQw4w9WgXcQ', self.folder, {}, lambda *a: None)
        info = {'videoId': 'dQw4w9WgXcQ', 'lengthSeconds': 3600, 'adaptiveFormats': []}
        with patch.object(media, '_fetch_json', return_value=info):
            with self.assertRaises(media.MediaSourceError) as ctx:
                media._download_invidious(BASE, 'dQw4w9WgXcQ', self.folder, {'_max_duration_ms': 60000}, lambda *a: None)
        self.assertEqual(ctx.exception.source_code, 'source_restricted')

    def test_youtube_size_exhaustion_reports_size_error(self):
        info = {
            'videoId': 'dQw4w9WgXcQ', 'title': 'Example', 'lengthSeconds': 60,
            'adaptiveFormats': [
                {'itag': '140', 'type': 'audio/mp4; codecs="mp4a.40.2"', 'encoding': 'aac',
                 'bitrate': '128000', 'clen': '100', 'url': BASE + '/audio'},
                {'itag': '134', 'type': 'video/mp4; codecs="avc1.4D401E"', 'encoding': 'h264',
                 'qualityLabel': '360p', 'bitrate': '500000', 'clen': '300', 'url': BASE + '/video-360'},
            ],
        }
        with patch.dict('os.environ', {'V2C_INVIDIOUS_URLS': BASE, 'V2C_PIPED_URLS': 'https://piped.example.test'}), \
                patch.object(media, '_fetch_json', return_value=info), \
                patch.object(media, '_download_http', side_effect=lambda url, target, *a: _write(target)), \
                patch.object(media, '_download_piped', side_effect=media._FallbackUnavailable('piped down')):
            with self.assertRaises(media.MediaSourceError) as ctx:
                media._fallback_download('YouTube', YOUTUBE, self.folder, {'_max_download_bytes': 200}, lambda *a: None)
        self.assertEqual(ctx.exception.source_code, 'source_restricted')
        self.assertIn('размер', str(ctx.exception))

    def test_youtube_fallback_tries_invidious_instances_then_piped(self):
        with patch.dict('os.environ', {'V2C_INVIDIOUS_URLS': 'https://a.example.test,https://b.example.test',
                                      'V2C_PIPED_URLS': 'https://piped.example.test'}), \
                patch.object(media, '_invidious_directory', return_value=[]), \
                patch.object(media, '_download_invidious', side_effect=[
                    media._FallbackUnavailable('a down'), media._FallbackUnavailable('b down')]) as invidious, \
                patch.object(media, '_download_piped', return_value=(self.folder / 'piped.mp4', 'Piped')) as piped:
            result = media._fallback_download('YouTube', YOUTUBE, self.folder, {}, lambda *a: None)
        self.assertEqual(result, (self.folder / 'piped.mp4', 'Piped'))
        self.assertEqual([c.args[0] for c in invidious.call_args_list],
                         ['https://a.example.test', 'https://b.example.test'])
        self.assertEqual(piped.call_args.args[0], 'https://piped.example.test')

    def test_tikwm_prefers_hd_then_falls_back_to_standard(self):
        vid = TIKTOK.rsplit('/', 1)[-1]
        payload = {'code': 0, 'data': {'id': vid, 'title': 'Clip', 'duration': 20,
                                       'hdplay': 'https://cdn.example.test/hd.mp4', 'hd_size': 900,
                                       'play': 'https://cdn.example.test/sd.mp4', 'size': 400}}
        calls = []
        def fake_download(url, target, opt, tick, limit):
            calls.append((url, limit))
            return _write(target)
        with patch.object(media, '_fetch_json', return_value=payload), \
                patch.object(media, '_download_http', side_effect=fake_download):
            path, title = media._download_tikwm(TIKTOK, vid, self.folder, {'_max_download_bytes': 500}, lambda *a: None)
        self.assertEqual((path.name, title), ('fallback.video.mp4', 'Clip'))
        self.assertEqual(calls, [('https://cdn.example.test/sd.mp4', 500)])

    def test_tikwm_rejects_other_video_and_photo_posts(self):
        vid = TIKTOK.rsplit('/', 1)[-1]
        for data in ({'id': '1', 'hdplay': 'https://cdn.example.test/hd.mp4'},
                     {'id': vid, 'images': ['https://cdn.example.test/a.jpg']}):
            with self.subTest(data=data):
                with patch.object(media, '_fetch_json', return_value={'code': 0, 'data': data}), \
                        patch.object(media, '_download_http') as download:
                    with self.assertRaises(media._FallbackUnavailable):
                        media._download_tikwm(TIKTOK, vid, self.folder, {}, lambda *a: None)
                    download.assert_not_called()

    def test_tiktok_size_exhaustion_reports_size_error(self):
        vid = TIKTOK.rsplit('/', 1)[-1]
        payload = {'code': 0, 'data': {'id': vid, 'title': 'Clip', 'duration': 20,
                                       'hdplay': 'https://cdn.example.test/hd.mp4', 'hd_size': 900}}
        with patch.object(media, '_fetch_json', return_value=payload), \
                patch.object(media, '_download_http') as download:
            with self.assertRaises(media.MediaSourceError) as ctx:
                media._fallback_download('TikTok', TIKTOK, self.folder, {'_max_download_bytes': 500}, lambda *a: None)
            download.assert_not_called()
        self.assertEqual(ctx.exception.source_code, 'source_restricted')

    def test_download_uses_fallback_on_bot_gate(self):
        try:
            import yt_dlp
        except ImportError:
            self.skipTest('yt-dlp unavailable')
        target = self.folder / 'combined.mp4'
        target.write_bytes(b'x')
        error = RuntimeError("Sign in to confirm you're not a bot")
        with patch.object(yt_dlp.YoutubeDL, 'extract_info', side_effect=error), \
                patch.object(media, '_fallback_download', return_value=(target, 'Title')) as fallback:
            self.assertEqual(media._download(YOUTUBE, self.folder, {}, lambda *a: None), (target, 'Title'))
        fallback.assert_called_once()

    def test_download_skips_fallback_for_private_video(self):
        try:
            import yt_dlp
        except ImportError:
            self.skipTest('yt-dlp unavailable')
        with patch.object(yt_dlp.YoutubeDL, 'extract_info', side_effect=RuntimeError('Private video')), \
                patch.object(media, '_fallback_download') as fallback:
            with self.assertRaises(media.MediaSourceError) as ctx:
                media._download(YOUTUBE, self.folder, {}, lambda *a: None)
        fallback.assert_not_called()
        self.assertEqual(ctx.exception.source_code, 'source_restricted')


if __name__ == '__main__':
    unittest.main()
