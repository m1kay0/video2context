from pathlib import Path
import subprocess,zipfile
from PIL import Image,ImageDraw
img=Image.new('RGBA',(256,256));d=ImageDraw.Draw(img)
d.rounded_rectangle((1,1,254,254),56,fill='#18191c')
for i,h in enumerate([32,94,152,112,64,28]):
 x=48+32*i
 d.rounded_rectangle((x-9,128-h//2,x+9,128+h//2),9,fill='#ff6938')
img.save('work/icon.ico')
with zipfile.ZipFile('work/program.zip','w',zipfile.ZIP_DEFLATED) as z:
 for name in ['app.py','engine.py','telemetry.py','web_contract.py','media.py','yttext.py','exporter.py','study.py','cli.py','ui/app.js','ui/style.css','ui/index.html','tests/synthetic_13min.srt','pack/packages.txt']:
  z.write(name)
 z.write('work/Ocr.exe','Ocr.exe')
 # Official Node distribution, prepared and checksum-verified by CI.
 node=Path('work/node/node.exe')
 if node.is_file():
  z.write(node,'bin/node.exe')
  z.write(node.parent/'LICENSE','bin/NODE-LICENSE.txt')
 z.write('tests/number.mp4','tests/number.mp4')
fx=Path(r'C:\Windows\Microsoft.NET\Framework64\v4.0.30319')
subprocess.run([str(fx/'csc.exe'),'/nologo','/target:winexe','/platform:x64','/optimize+','/win32icon:work\\icon.ico','/out:outputs\\Video2Context-1.1.1.exe','/r:System.IO.Compression.dll','/r:System.IO.Compression.FileSystem.dll','/resource:work\\runtime.zip,runtime','/resource:work\\program.zip,program','/codepage:65001','/r:System.Web.Extensions.dll',r'pack\Launcher.cs',r'pack\Studio.cs'],check=True)

