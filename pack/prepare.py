"""Build the portable runtime from a clean Windows Python installation."""
from pathlib import Path
import subprocess
import sys
import tempfile
import zipfile

if sys.platform != "win32" or sys.version_info[:2] != (3, 12) or sys.maxsize < 2**32:
    raise SystemExit("Build with Windows Python 3.12 x64")
root = Path(sys.base_prefix)
with tempfile.TemporaryDirectory(dir="work") as tmp:
    wheels = Path(tmp)
    pip = [sys.executable, "-m", "pip"]
    subprocess.run(pip + ["download", "--only-binary=:all:", "-r", "requirements.txt", "-d", tmp], check=True)
    subprocess.run(pip + ["install", "--no-index", "--find-links", tmp, "-r", "requirements.txt"], check=True)
    subprocess.run(pip + ["check"], check=True)
    packages = []
    for wheel in wheels.glob("*.whl"):
        with zipfile.ZipFile(wheel) as z:
            folder, = [name.split("/")[0] for name in z.namelist() if name.endswith(".dist-info/WHEEL")]
            packages.append(folder)
    required=set(Path("pack/packages.txt").read_text().split())
    expected={p for p in required if p.startswith(("yt_dlp-","yt_dlp_ejs-"))}
    if len(expected)!=2 or not expected.issubset(packages):
        raise SystemExit("yt-dlp or EJS differs from pack/packages.txt")
    Path("pack/packages.txt").write_text("\n".join(sorted(packages)) + "\n", encoding="utf-8")
    archive = wheels / "python.zip"
    with zipfile.ZipFile(archive, "w") as out:
        for folder in ("Lib", "DLLs"):
            for f in (root / folder).rglob("*"):
                rel = f.relative_to(root)
                if f.is_file() and not {"__pycache__", "site-packages", "test", "ensurepip", "tkinter", "idlelib"}.intersection(rel.parts):
                    out.write(f, rel)
        for name in ("python.exe", "python3.dll", "python312.dll", "vcruntime140.dll", "vcruntime140_1.dll", "LICENSE.txt"):
            out.write(root / name, name)
    subprocess.run([sys.executable, "pack/runtime.py", str(archive), tmp], check=True)
