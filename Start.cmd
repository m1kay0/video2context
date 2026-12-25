@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
set "PYTHONUTF8=1"
set "V2C_PY="
for %%P in (".venv\Scripts\python.exe" "py -3.12" "py -3.11" "python") do (
    if not defined V2C_PY (
        %%~P -c "import sys; sys.exit(0 if sys.version_info[:2] in [(3,11),(3,12)] and sys.maxsize>2**32 else 1)" >nul 2>&1
        if not errorlevel 1 set "V2C_PY=%%~P"
    )
)
if not defined V2C_PY (
    echo Python 3.11 or 3.12 x64 is required. Install it from python.org with the Windows launcher.
    goto fail
)
%V2C_PY% app.py %* || goto fail
exit /b 0
:fail
echo Video2Context failed. See the messages above.
pause
exit /b 1
