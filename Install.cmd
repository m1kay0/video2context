@echo off
setlocal EnableExtensions DisableDelayedExpansion
cd /d "%~dp0" || exit /b 1
echo Install the video and speech packages listed in requirements.txt into .venv?
echo Internet connection required. No system Python packages will be changed.
choice /C YN /N /M "Proceed [Y/N]? "
if not "%errorlevel%"=="1" exit /b 1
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
if not exist ".venv\Scripts\python.exe" (
    %V2C_PY% -m venv .venv || goto fail
)
set "PY=.venv\Scripts\python.exe"
"%PY%" -m pip --require-virtualenv install --only-binary=:all: -r requirements.txt || goto fail
"%PY%" -m pip check || goto fail
"%PY%" -c "import av, numpy, PIL, faster_whisper, yt_dlp" || goto fail
echo Installed. Run Start.cmd to open Video2Context.
pause
exit /b 0
:fail
echo Video2Context failed. See the messages above.
pause
exit /b 1
