"""Repack standard Windows Python and matching dependency wheels, never user project data."""
from pathlib import Path
import zipfile,sys
stdlib=Path(sys.argv[1])
wheels=Path(sys.argv[2])
want=set(Path('pack/packages.txt').read_text().split())
seen=set()
with zipfile.ZipFile('work/runtime.zip','w',zipfile.ZIP_DEFLATED,compresslevel=2) as out:
    with zipfile.ZipFile(stdlib) as z:
        for name in z.namelist():
            if name.startswith(('Lib/','DLLs/')) or name in ('python.exe','python312.dll','python3.dll','vcruntime140.dll','vcruntime140_1.dll','LICENSE.txt'):
                if not name.startswith(('Lib/ensurepip/','Lib/site-packages/','Lib/test/','Lib/idlelib/','Lib/tkinter/')) and not name.endswith('/'):
                    out.writestr(name,z.read(name))
    for f in wheels.rglob('*'):
        if f.suffix not in ('.body','.whl') or not zipfile.is_zipfile(f):continue
        with zipfile.ZipFile(f) as z:
            tags=[s.split('/')[0] for s in z.namelist() if s.endswith('.dist-info/WHEEL')]
            if len(tags)!=1 or tags[0] not in want or tags[0] in seen:continue
            seen.add(tags[0])
            for name in z.namelist():
                if name.endswith('/'):continue
                if '..' in name.split('/') or '\\' in name or ':' in name or name.startswith('/'):raise ValueError(name)
                out.writestr('Lib/site-packages/'+name,z.read(name))
    if seen!=want: raise RuntimeError(f"Missing wheel metadata: {want-seen}")
print('Packaged',len(seen),'wheels')

