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
            with patch.object(yt_dlp.YoutubeDL,'extract_info',side_effect=error), patch.object(media,'_public_vtt') as fallback, \
                    patch.object(media,'_fallback_download',side_effect=media._FallbackUnavailable('offline')):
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

    def test_ocr_recovers_after_frame_failure(self):
        import numpy as np
        from PIL import Image
        class Frame:
            def __init__(self,n): self.n=n
            def reformat(self,**kwargs): return self
            def to_ndarray(self): return np.full((216,384),self.n,dtype=np.uint8)
            def to_image(self): return Image.fromarray(self.to_ndarray())
        from unittest.mock import Mock
        reader=Mock(side_effect=[RuntimeError('frame error'),('Recovered',[]),('Next',[])])
        samples=[(0,Frame(255)),(700,Frame(255)),(1400,Frame(0))]
        s=self.folder/'recover.mp4';s.touch()
        with patch.object(media,'_probe',return_value=(2000,0,None,0)), patch.object(media,'_decoded',return_value=samples), patch.object(media,'_tesseract',return_value=(reader,'eng')):
            r=self.run_file(s,ocr_lang='en')
        self.assertTrue(r['partial'])
        self.assertEqual(r['metrics']['ocr_errors'],1)
        self.assertEqual(r['metrics']['ocr_calls'],3)
        self.assertEqual([x['text'] for x in r['events'] if x['kind']=='screen_text'],['Recovered','Next'])

    def test_tesseract_scale_remaps_boxes(self):
        from PIL import Image
        import io
        from types import SimpleNamespace
        def fake(args,**kwargs):
            if '--list-langs' in args:
                return SimpleNamespace(stdout=b'eng\n')
            image = Image.open(io.BytesIO(kwargs['input']))
            self.assertEqual(image.size,(400,200))
            self.assertIn('user_defined_dpi=300',args)
            return SimpleNamespace(stdout=b'block_num\tpar_num\tline_num\ttext\tleft\ttop\twidth\theight\tconf\n1\t1\t1\tHello\t20\t40\t80\t20\t91\n')
        with patch.object(media.shutil,'which',return_value='/usr/bin/tesseract'), patch.object(media.subprocess,'run',side_effect=fake):
            reader,lang=media._tesseract('en')
            self.assertEqual(lang,'eng')
            text,boxes=reader(Image.new('RGB',(200,100)),False)
            self.assertEqual(text,'Hello')
            self.assertEqual(boxes[0]['xywh'],[10,20,40,10])

    def test_asr_parameters_and_measured_confidence(self):
        import numpy as np,sys
        from types import SimpleNamespace,ModuleType
        from unittest.mock import Mock
        word=SimpleNamespace(word=' API',start=0.1,end=0.5,probability=0.8)
        seg=SimpleNamespace(start=0.1,end=0.5,text='API',words=[word])
        model=Mock()
        model.transcribe.return_value=([seg],SimpleNamespace(language='en',duration=1.0,duration_after_vad=0.6))
        fw=ModuleType('faster_whisper'); fw.WhisperModel=Mock(return_value=model)
        util=ModuleType('faster_whisper.utils'); util.download_model=Mock(return_value=str(self.folder))
        for name in ('model.bin','config.json','tokenizer.json'):
            (self.folder/name).write_text('fixture')
        stats={};speech=[]
        with patch.dict(sys.modules,{'faster_whisper':fw,'faster_whisper.utils':util}), patch.object(media,'_pcm',return_value=[(0,np.ones(16000,dtype=np.float32))]), patch.object(media,'_tones',return_value=[]):
            ok=media._recognize(None,0,0,0,1000,{'mode':'detail','device':'cpu','_asr_title':'API and GitHub'},stats,lambda *a:None,[],speech,[],False)
        self.assertTrue(ok)
        opts=model.transcribe.call_args.kwargs
        self.assertEqual(opts['beam_size'],5)
        self.assertEqual(opts['vad_parameters']['min_silence_duration_ms'],2000)
        self.assertEqual(opts['hotwords'],'API GitHub')
        self.assertEqual(stats['asr_calls'],1)
        self.assertEqual(stats['asr_vad_removed_ms'],400)
        self.assertAlmostEqual(speech[0]['mean_word_probability'],0.8)

if __name__=='__main__':
    unittest.main()
