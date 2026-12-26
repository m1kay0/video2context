"""Local desktop host. No third-party dependencies for subtitle projects."""
import os, sys, json, socket, time, threading, secrets, subprocess, webbrowser, re, mimetypes, shutil
from pathlib import Path
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs
from importlib.util import find_spec
from http.client import HTTPConnection, HTTPException
from engine import Engine, ACTIVE
import exporter

ROOT=Path(__file__).resolve().parent
HOME=Path(os.environ.get("V2C_HOME") or Path(os.environ.get("LOCALAPPDATA",Path.home()))/"Video2Context")
TOKEN=secrets.token_urlsafe(32)
leases={}
studio_clients={}
lease_lock=threading.Lock()
from diagnostics import clean
def trace(event,exc=None):
    event=clean(event)
    # Never log exception strings: URLs, captions or paths may occur in them.
    kind=' '+type(exc).__name__ if exc is not None else ''
    try:
        with (HOME/'startup.log').open('a',encoding='utf8') as fp:
            fp.write(f'{time.strftime("%Y-%m-%d %H:%M:%S")} [{os.getpid()}] {event}{kind}\n')
    except OSError:
        pass

def leased():
    now=time.monotonic()
    with lease_lock:
        for key in list(leases):
            if leases[key]<=now:
                del leases[key]
        return bool(leases)
SUFFIXES={'.srt','.vtt','.txt','.mp4','.webm','.mov','.mkv','.wav','.mp3','.m4a','.avi','.flac','.ogg'}
def pick(folder=False):
    code="""Add-Type -AssemblyName System.Windows.Forms
[Console]::OutputEncoding=[Text.UTF8Encoding]::new()
""" + ("""$d=New-Object Windows.Forms.FolderBrowserDialog
if($d.ShowDialog() -eq 'OK'){[Console]::Write($d.SelectedPath)}""" if folder else """$d=New-Object Windows.Forms.OpenFileDialog
$d.Filter='Media|*.mp4;*.mov;*.webm;*.mkv;*.wav;*.mp3;*.m4a;*.avi;*.flac;*.ogg;*.srt;*.vtt;*.txt'
if($d.ShowDialog() -eq 'OK'){[Console]::Write($d.FileName)}""")
    return subprocess.check_output(['powershell.exe','-NoProfile','-STA','-Command',code],creationflags=0x08000000).decode('utf8').strip()
def dispatch(op,p):
    jid=p.get('id','')
    if op=='protocol-111':return True
    if op=='studio':
        client=p.get('client','')
        if not re.fullmatch('[a-f0-9]{32}',client):raise ValueError('Invalid client')
        if p.get('ready'):studio_clients[client]=time.monotonic()
        if p.get('closed'):studio_clients[client]=0
        seen=studio_clients.get(client)
        return {'ready':bool(seen and time.monotonic()-seen<100),'closed':seen==0}
    if op=='host-lease':
        key=p.get('key','')
        if not re.fullmatch('[a-f0-9]{32}',key):raise ValueError('Invalid host id')
        with lease_lock:
            if p.get('release'):leases.pop(key,None)
            else:leases[key]=time.monotonic()+15
        return True
    if op=='prefs':
        path=HOME/'ui.json'
        if p.get('theme') in ('auto','light','dark'):
            path.write_text(json.dumps({'theme':p['theme'],'motion':bool(p.get('motion'))}),encoding='utf8')
        return json.loads(path.read_text(encoding='utf8')) if path.exists() else {}
    if op=='list':return engine.list()
    if op=='stop-test' and '--test' in sys.argv:
        global last
        last=0
        return True
    if op=='check':
        ocr=ROOT/'Ocr.exe'
        from media import download_versions,component_problem
        versions=download_versions()
        issue=component_problem(versions)
        return {k:find_spec(k) is not None for k in ['av','PIL','faster_whisper','yt_dlp','numpy']} | {'Windows OCR':ocr.exists(),'tesseract':bool(shutil.which('tesseract') or Path('C:/Program Files/Tesseract-OCR/tesseract.exe').exists()),'ollama':bool(shutil.which('ollama')),'ffmpeg':bool(shutil.which('ffmpeg')),'home':str(HOME),'js_runtime':bool(__import__('media')._js_runtimes()),'versions':versions,'component_issue':issue}
    if op=='pick':return pick()
    if op=='run':
        s=p['source'].strip().strip('"')
        if '://' not in s:
            if s.startswith(('\\\\','//')) or Path(s).suffix.lower() not in SUFFIXES or not Path(s).is_file():raise ValueError('Выберите доступный локальный медиафайл или субтитры.')
        return engine.enqueue(s,p['options'],p.get('request_id'))
    if op in ('cancel','retry'):return getattr(engine,op)(jid)
    if op=='result':return engine.result(jid)
    if op=='edit':
        events=engine.result(jid,original=p.get('reset',False))['events']
        if not p.get('reset'):
            e=events[int(p['index'])]
            e['text']=p['text']
            e['edited']=True
        engine.save_events(jid,events)
        return True
    if op in ('export','save'):
        r=engine.result(jid)
        if 'indices' in p:r['events']=[r['events'][i] for i in p['indices']];r['warnings']=[*r.get('warnings',[]),'Экспортирована только выборка событий']
        files=exporter.render(r,int(p.get('budget',0)))
        if op=='export':return files
        folder=pick(True)
        if not folder:return ''
        out=Path(folder)/('Video2Context-'+time.strftime('%Y%m%d-%H%M%S'))
        exporter.write(files,out)
        os.startfile(str(out))
        return str(out)
    raise ValueError('Неизвестная команда')

class Handler(BaseHTTPRequestHandler):
    def log_message(self,*a):pass
    def headers_for(self,n,mime,code=200):
        self.send_response(code)
        self.send_header('Content-Type',mime)
        self.send_header('Content-Length',str(n))
        self.send_header('Cache-Control','no-store')
        self.send_header('Referrer-Policy','no-referrer')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('Content-Security-Policy',"default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; object-src 'none'")
    def reply(self,b,mime='application/json',code=200):
        if not isinstance(b,bytes):b=json.dumps(b,ensure_ascii=False,default=str).encode()
        self.headers_for(len(b),mime,code);self.end_headers();self.wfile.write(b)
    def valid(self):
        return self.headers.get('Host')==address and self.path.startswith('/'+TOKEN+'/')
    def do_GET(self):
        if self.path=='/favicon.ico':return self.reply(b'','image/x-icon',204)
        if not self.valid():return self.send_error(403)
        u=urlsplit(self.path)
        item=u.path.split('/')[-1] or 'index.html'
        if item in ('index.html','style.css','app.js'):
            return self.reply((ROOT/'ui'/item).read_bytes(),{'index.html':'text/html; charset=utf-8','style.css':'text/css','app.js':'text/javascript'}[item])
        if item=='frame':
            q=parse_qs(u.query)
            job=q.get('id',[''])[0]
            ms=q.get('ms',[''])[0]
            if re.fullmatch('[a-zA-Z0-9_-]+',job) and ms.isdigit():
                f=HOME/'jobs'/job/'frames'/(ms+'.jpg')
                if f.is_file():return self.reply(f.read_bytes(),'image/jpeg')
            return self.send_error(404)
        if item!='stream':return self.send_error(404)
        try:
            q=parse_qs(u.query)
            r=engine.result(q['id'][0])
            f=Path(r['video_path'])
            if not f.is_file() or f.suffix.lower() not in SUFFIXES-{'.srt','.vtt','.txt'}:raise ValueError
            n=f.stat().st_size
            m=re.fullmatch(r'bytes=(\d+)-(\d*)',self.headers.get('Range',''))
            a,b=(int(m[1]),min(int(m[2] or n-1),n-1)) if m else (0,n-1)
            if a>b:return self.send_error(416)
            self.headers_for(b-a+1,mimetypes.guess_type(f.name)[0] or 'video/mp4',206 if m else 200)
            self.send_header('Accept-Ranges','bytes')
            if m:self.send_header('Content-Range',f'bytes {a}-{b}/{n}')
            self.end_headers()
            with f.open('rb') as fp:
                fp.seek(a)
                while a<=b:
                    chunk=fp.read(min(262144,b-a+1))
                    if not chunk:break
                    self.wfile.write(chunk);a+=len(chunk)
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception:self.send_error(404)
    def do_POST(self):
        global last
        if not self.valid() or self.headers.get('Origin')!='http://'+address or self.headers.get('X-V2C')!='1':return self.send_error(403)
        last=time.monotonic()
        try:
            n=int(self.headers.get('Content-Length','0'))
            op=self.path.split('/')[-1]
            if op=='upload':
                ext=self.headers.get('X-Ext','').lower()
                if ext not in SUFFIXES or not 0<n<shutil.disk_usage(HOME).free-104857600:raise ValueError('Проверьте формат и свободное место.')
                path=HOME/'imports'/(secrets.token_hex(10)+ext)
                path.parent.mkdir(exist_ok=True)
                if ext=='.txt':
                    prefix=self.rfile.read(min(1024,n))
                    if not prefix or b'netscape http cookie file' in prefix.lower():
                        raise ValueError('Файл сессии нельзя загружать как текст.')
                    n-=len(prefix)
                else:
                    prefix=b''
                with path.open('xb') as f:
                    f.write(prefix)
                    while n:
                        chunk=self.rfile.read(min(n,1048576))
                        if not chunk:raise ValueError('Загрузка прервана')
                        f.write(chunk);n-=len(chunk)
                return self.reply(str(path))
            if n>10000000:raise ValueError('Слишком большой запрос')
            self.reply(dispatch(op,json.loads(self.rfile.read(n))))
        except Exception as e:self.reply({'error':clean(str(e))},code=400)

def launch(url):
    chrome=Path(os.environ.get('ProgramFiles','C:/Program Files'))/'Google/Chrome/Application/chrome.exe'
    if chrome.is_file():subprocess.Popen([str(chrome),'--app='+url,'--window-size=1320,880'])
    else:webbrowser.open(url)

def watch_parent():
    detached=threading.Event()
    def consume():
        try:
            if os.name=='nt':
                # Blocking reads on shared stdin can stall a Windows spawn child.
                import msvcrt,ctypes
                handle=ctypes.c_void_p(msvcrt.get_osfhandle(sys.stdin.fileno()))
                available=ctypes.c_ulong()
                while ctypes.windll.kernel32.PeekNamedPipe(handle,None,0,None,ctypes.byref(available),None):
                    if available.value:
                        os.read(sys.stdin.fileno(),min(256,available.value))
                    time.sleep(.25)
            else:
                while os.read(sys.stdin.fileno(),256):pass
        except (OSError,ValueError,AttributeError) as exc:
            trace('control pipe failed',exc)
        finally:
            trace('native shell detached')
            detached.set()
    threading.Thread(target=consume,daemon=True,name='host-stdin').start()
    return detached

def contact(url,op,payload):
    match=re.fullmatch(r'http://127\.0\.0\.1:([0-9]{1,5})/([A-Za-z0-9_-]{43})/',url)
    if not match or not 1<=int(match[1])<=65535:return False
    c=HTTPConnection('127.0.0.1',int(match[1]),timeout=1.5)
    try:
        c.request('POST','/'+match[2]+'/'+op,body=json.dumps(payload),
                  headers={'Origin':'http://127.0.0.1:'+match[1],'X-V2C':'1'})
        with c.getresponse() as r:
            return r.status==200 and r.read(1)==(b'[' if op=='list' else b't')
    except (OSError,HTTPException):
        return False
    finally:
        c.close()

def join_existing(endpoint,native,until):
    try:url=endpoint.read_text(encoding='ascii').strip()
    except (OSError,UnicodeError):return False
    key=secrets.token_hex(16)
    supports_lease=contact(url,'host-lease',{'key':key}) if native else False
    if not supports_lease and not contact(url,'list',{}):return False
    if not contact(url,'protocol-111',{}):
        if supports_lease:contact(url,'host-lease',{'key':key,'release':True})
        if native:print('LEGACY',flush=True)
        trace('incompatible app already running')
        return True
    trace('attached to existing host')
    if not native:
        if '--test' in sys.argv:print(url,flush=True)
        else:launch(url)
        return True
    try:
        print(url,flush=True)
        failed=0
        while not until.wait(3):
            ok=contact(url,'host-lease',{'key':key}) if supports_lease else contact(url,'list',{})
            failed=0 if ok else failed+1
            if failed>=3:raise ConnectionError('Existing host disconnected')
    finally:
        if supports_lease:contact(url,'host-lease',{'key':key,'release':True})
    return True

def main():
    global engine,address,last
    HOME.mkdir(parents=True,exist_ok=True)
    native='--native' in sys.argv
    trace('starting native host' if native else 'starting web host')
    until=watch_parent() if native else None
    endpoint=HOME/'session.txt'
    deadline=time.monotonic()+6
    while True:
        try:
            engine=Engine(HOME)
            break
        except RuntimeError:
            if join_existing(endpoint,native,until):return
            if time.monotonic()>=deadline:
                trace('queue locked without responsive host')
                raise
            time.sleep(.15)
    try:
        with ThreadingHTTPServer(('127.0.0.1',0),Handler) as srv:
            address='127.0.0.1:'+str(srv.server_port)
            url='http://'+address+'/'+TOKEN+'/'
            last=time.monotonic()
            endpoint.write_text(url,encoding='ascii')
            trace('host ready')
            if native or '--test' in sys.argv:print(url,flush=True)
            else:launch(url)
            srv.timeout=.35
            while True:
                idle=until.is_set() if native else time.monotonic()-last>=600
                if idle and not leased() and not any(j['state'] in ACTIVE for j in engine.list()):
                    break
                srv.handle_request()
            trace('queue drained' if native else 'web timeout or test stop')
    finally:
        try:endpoint.unlink(missing_ok=True)
        except OSError as exc:trace('session cleanup failed',exc)
        engine.close()
        trace('host closed')
if __name__=='__main__':
    import multiprocessing
    multiprocessing.freeze_support()
    try:main()
    except Exception as exc:
        trace('fatal host error',exc)
        print('Video2Context host failed: '+type(exc).__name__,file=sys.stderr,flush=True)
        sys.exit(1)
