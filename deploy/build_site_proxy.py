"""Generate the Sites Worker from the same web source as the server."""
from pathlib import Path
import base64
import json
import sys
import re
import runpy
ROOT=Path(__file__).resolve().parents[1]
types={'index.html':'text/html; charset=utf-8','style.css':'text/css; charset=utf-8',
       'app.js':'text/javascript; charset=utf-8','sw.js':'text/javascript; charset=utf-8',
       'manifest.webmanifest':'application/manifest+json','icon-192.png':'image/png','icon-512.png':'image/png'}
assets={}
for name,mime in types.items():
    p=ROOT/'web'/name
    if not p.exists(): continue
    binary=name.endswith('.png')
    assets['/'+name]=dict(mime=mime,binary=binary,body=base64.b64encode(p.read_bytes()).decode() if binary else p.read_text(encoding="utf-8"))
template=(ROOT/'deploy'/'site_proxy.mjs').read_text(encoding="utf-8")
assert '/* V2C_ASSETS */ {}' in template
contract=runpy.run_path(str(ROOT/'web_contract.py'))
value=json.dumps(dict(version=contract['VERSION'],max_upload=contract['MAX_UPLOAD']), separators=(',',':'))
template,count=re.subn(r'/\* V2C_CONTRACT \*/ \{[^}]*\}', lambda _: value, template)
assert count == 1
out=Path(sys.argv[1])
out.parent.mkdir(parents=True,exist_ok=True)
out.write_text(template.replace('/* V2C_ASSETS */ {}',json.dumps(assets,ensure_ascii=True)),encoding='utf-8')
