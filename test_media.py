import media, unittest, tempfile, wave, math, struct
from pathlib import Path
from unittest.mock import patch

class TestMedia(unittest.TestCase):
    def test_youtube_public_captions(self):
        import io
        try:import yt_dlp
        except ImportError:self.skipTest('yt-dlp unavailable')
        vid='0123456789A'
        for ext,raw in [('vtt',b'WEBVTT\n\n00:00:00.000 --> 00:00:02.000\nhello'),
                        ('json3',b'{"events":[{"tStartMs":0,"dDurationMs":2000,"segs":[{"utf8":"hello"}]}]}')]:
            info={'id':vid,'availability':'public','automatic_captions':{'en-orig':[dict(ext=ext,url='https://www.youtube.com/api/timedtext?v='+vid)]}}
            error=RuntimeError('HTTP Error 403: Forbidden')
            with patch.object(yt_dlp.YoutubeDL,'extract_info',side_effect=error), patch.object(media,'_public_vtt') as fallback:
                with self.assertRaisesRegex(RuntimeError,'HTTP 403'):self.run_file('https://youtu.be/'+vid)
                fallback.assert_not_called()
            with patch.object(yt_dlp.YoutubeDL,'extract_info',return_value=info), patch.object(yt_dlp.YoutubeDL,'urlopen',return_value=io.BytesIO(raw)):
                result=self.run_file('https://youtu.be/'+vid,captions_only=True)
                self.assertFalse(result['partial'])
                self.assertEqual(result['events'][0]['text'],'hello')
                self.assertEqual(result['events'][0]['source'],'youtube-auto')
                self.assertFalse(result['video_path'])
            info['availability']='private'
            with patch.object(yt_dlp.YoutubeDL,'extract_info',return_value=info), patch.object(yt_dlp.YoutubeDL,'urlopen') as fetch:
                with self.assertRaisesRegex(RuntimeError,'не вернул публичные'):self.run_file('https://youtu.be/'+vid,captions_only=True)
                fetch.assert_not_called()

    def test_empty_webvtt_cue_is_valid(self):
        path=self.folder/'empty.vtt'
        path.write_text('WEBVTT\n\n00:00.000 --> 00:01.000\nhello\n\n00:01.000 --> 00:02.000\n<c> </c>\n\nNOTE\nmetadata',encoding='utf8')
        result=self.run_file(path)
        self.assertEqual(len(result['events']),1)
        self.assertFalse(any('повреждённых' in w for w in result['warnings']))

    def test_full_online_analysis_requires_video_stream(self):
        path=self.folder/'audio.wav'
        with patch.object(media,'_download',return_value=(path,'audio')),patch.object(media,'_probe',return_value=(1000,0,0,None)):
            path.touch()
            with self.assertRaisesRegex(RuntimeError,'без видеодорожки'):self.run_file('https://youtu.be/0123456789A',mode='balanced')

    def test_missing_model(self):
        try:
            import faster_whisper.utils
        except ImportError:
            self.skipTest('Whisper unavailable')
        s = self.folder/'voice.wav'
        with wave.open(str(s),'wb') as f:
            f.setparams((1,2,16000,0,'NONE',''))
            f.writeframes(b'\x11\x01'*16000)
        with patch.object(faster_whisper.utils,'download_model', side_effect=FileNotFoundError()) as dl:
            with self.assertRaisesRegex(RuntimeError,'Разрешите загрузку'):
                self.run_file(s, mode='speech', device='cpu')
            dl.assert_called_once_with('base',local_files_only=True)

    def test_youtube_offline(self):
        try:
            import yt_dlp
        except ImportError:
            self.skipTest('yt-dlp unavailable')
        def fake(ydl, url, download):
            self.assertEqual(url,'https://www.youtube.com/watch?v=0123456789A')
            path = self.folder/'source.webm'
            path.write_bytes(b'local-fixture')
            return dict(id='0123456789A',title='Тест',ext='mp4',requested_downloads=[dict(filepath=str(path))])
        with patch.object(yt_dlp.YoutubeDL,'extract_info',fake):
            path,title=media._download('https://youtu.be/0123456789A?t=12',self.folder.resolve(),{},lambda *args:None)
            self.assertEqual(path.name,'source.webm')
            self.assertEqual(title,'Тест')

    def test_mp4_streams(self):
        try:
            import av
        except ImportError:
            self.skipTest('PyAV unavailable')
        import numpy as np
        s = self.folder/'тест.mp4'
        with av.open(str(s),'w') as f:
            video = f.add_stream('libx264', rate=10)
            video.width, video.height, video.pix_fmt = 320,180,'yuv420p'
            audio = f.add_stream('aac',rate=48000)
            audio.layout='mono'
            for i in range(25):
                frame = av.VideoFrame.from_ndarray(np.full((180,320,3),255 if i<10 else 0,dtype=np.uint8),format='rgb24')
                frame.pts=i
                f.mux(video.encode(frame))
                a = np.zeros((1,4800),dtype='float32')
                if 12<=i<15:
                    a[0,:]=.5*np.sin(np.arange(4800)*2*np.pi*1000/48000)
                sound = av.AudioFrame.from_ndarray(a,format='fltp',layout='mono')
                sound.sample_rate=48000
                sound.pts=i*4800
                f.mux(audio.encode(sound))
            f.mux(video.encode())
            f.mux(audio.encode())
        mux=media._combine(s,s,self.folder,lambda *a:None)
        self.assertIsNotNone(media._probe(mux)[2])
        self.assertIsNotNone(media._probe(mux)[3])
        r=self.run_file(s,start_ms=250,end_ms=2300,mode='detail',_cached={'speech':[]})
        self.assertTrue(any(x['kind']=='sound' and 1100<x['start_ms']<1300 for x in r['events']),r)
        self.assertEqual([x['start_ms'] for x in r['events'] if x['kind']=='visual_change'],[250,1000],r)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def run_file(self,file, **opt):
        return media.analyze(str(file), self.folder, opt, lambda *args:None,lambda:False)

    def test_subtitles(self):
        s = self.folder/'字幕.srt'
        s.write_text('1\n00:00:00,000 --> 00:00:01,000\nПривет!\n\n2\n00:12:59,000 --> 00:13:00,000\nФинал',encoding='utf8')
        result = self.run_file(s,start_ms=800,end_ms=779500)
        self.assertEqual(result['duration_ms'],780000)
        self.assertEqual(result['events'][0]['start_ms'],800)
        self.assertEqual(result['events'][1]['end_ms'],779500)
        v = self.folder/'test.vtt'
        v.write_text('WEBVTT\n\n00:00.100 --> 00:02.500 align:start\n<b>Hi!</b> &amp; Bye\n',encoding='utf8')
        self.assertEqual(self.run_file(v)['events'][0]['text'],'Hi! & Bye')
        with self.assertRaises(InterruptedError):
            media.analyze(str(v),self.folder,{},lambda *args:None,lambda:True)
        with self.assertRaises(ValueError):
            self.run_file(v,start_ms=3000)

    def test_youtube_id(self):
        for value in ('https://www.youtube.com/watch?v=0123456789A&list=foo','https://youtu.be/0123456789A?t=13','https://youtube.com/shorts/0123456789A'):
            self.assertEqual(media.youtube_id(value),'0123456789A')
        for value in ('https://www.youtube.com.attacker.test/watch?v=0123456789A','https://user@youtu.be/0123456789A','https://example.com','file:///x'):
            self.assertIsNone(media.youtube_id(value))

    def test_wave(self):
        s=self.folder/'pure.wav'
        with wave.open(str(s),'wb') as f:
            f.setparams((1,2,16000,0,'NONE',''))
            f.writeframes(b'\x00\x00'*16000 + b''.join(struct.pack('<h', int(18000*math.sin(2*math.pi*i/16))) for i in range(3200)))
        self.assertFalse(self.run_file(s,end_ms=990,mode='speech')['partial'])
        r=self.run_file(s,mode='detail',_cached={'speech':[]})
        self.assertEqual(r['events'][0]['kind'],'sound')
        self.assertEqual(r['events'][0]['start_ms'],1000)
        self.assertEqual(r['events'][0]['end_ms'],1200)

    def test_screen_sampling(self):
        import numpy as np
        from PIL import Image
        class Frame:
            def __init__(self,n):
                self.n=n
            def reformat(self,**kwargs):
                return self
            def to_ndarray(self):
                return np.full((216,384),self.n,dtype=np.uint8)
            def to_image(self):
                return Image.fromarray(self.to_ndarray())
        s=self.folder/'source.mp4'
        s.touch()
        samples = [(0,Frame(255)),(700,Frame(255)),(1200,Frame(0)),(2000,Frame(255))]
        with patch.object(media,'_probe',return_value=(2500,0,None,0)), patch.object(media,'_decoded',return_value=samples), patch.object(media,'_tesseract',return_value=(lambda im,d: ('25' if im.getpixel((0,0)) else '40',[]),'rus+eng')):
            r=self.run_file(s)
        screen=[e for e in r['events'] if e['kind']=='screen_text']
        self.assertEqual([x['text'] for x in screen],['25','40','25'])
        self.assertEqual(screen[0]['end_ms'],1200)
        self.assertEqual(r['metrics']['frames_saved'],3)
        self.assertTrue((self.folder/'frames'/'1200.jpg').is_file())

if __name__=='__main__':
    unittest.main()
