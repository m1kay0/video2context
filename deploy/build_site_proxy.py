"""Generate the Sites Worker from the same web source as the server."""
from pathlib import Path
import base64
import json
import sys
ROOT=Path(__file__).resolve().parents[1]
types={'index.html':'text/html; charset=utf-8','style.css':'text/css; charset=utf-8',
       'app.js':'text/javascript; charset=utf-8','icon-192.png':'image/png','icon-512.png':'image/png'}
assets={}
for name,mime in types.items():
    p=ROOT/'web'/name
    if not p.exists(): continue
    binary=name.endswith('.png')
    assets['/'+name]=dict(mime=mime,binary=binary,body=base64.b64encode(p.read_bytes()).decode() if binary else p.read_text())
template=(ROOT/'deploy'/'site_proxy.mjs').read_text()
assert '/* V2C_ASSETS */ {}' in template
out=Path(sys.argv[1])
out.parent.mkdir(parents=True,exist_ok=True)
out.write_text(template.replace('/* V2C_ASSETS */ {}',json.dumps(assets,ensure_ascii=True)),encoding='utf-8')
