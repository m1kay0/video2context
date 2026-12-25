@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if not exist work mkdir work
if not exist outputs mkdir outputs
set "fx=%SystemRoot%\Microsoft.NET\Framework64\v4.0.30319"
set "wm=%SystemRoot%\System32\WinMetadata"
"%fx%\csc.exe" /nologo /target:exe /out:work\Ocr.exe /r:"%fx%\System.Runtime.WindowsRuntime.dll" /r:"%fx%\System.Runtime.dll" /r:"%wm%\Windows.Foundation.winmd" /r:"%wm%\Windows.Media.winmd" /r:"%wm%\Windows.Globalization.winmd" /r:"%wm%\Windows.Graphics.winmd" /r:"%wm%\Windows.Storage.winmd" pack\Ocr.cs || exit /b 1
python -m venv .venv-build || exit /b 1
set "py=.venv-build\Scripts\python.exe"
"%py%" pack\prepare.py || exit /b 1
"%py%" pack\build.py || exit /b 1
