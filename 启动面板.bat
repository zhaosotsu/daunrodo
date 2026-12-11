@echo off
rem daunrodo launcher - ASCII only, keep it that way for safe cmd parsing.
chcp 65001 >nul
cd /d "%~dp0"
title daunrodo

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "VENV=%~dp0.venv"
set "NAPI=%~dp0vendor\NeteaseCloudMusicApi"

if not exist "%VENV%\Scripts\python.exe" call :make_env
if not exist "%VENV%\Scripts\python.exe" exit /b 1

rem Use the system interpreter and put the venv packages on PYTHONPATH.
rem The venv python.exe launcher runs as a low integrity process on some
rem machines, and then cannot write outside the project folder (downloads
rem fail with "Permission denied" at 99%%). The system python has full rights.
set "PYEXE="
for /f "usebackq delims=" %%i in (`powershell -NoProfile -Command "$m=(Select-String -Path '%VENV%\pyvenv.cfg' -Pattern '^home\s*=\s*(.+)$').Matches; if($m){$m[0].Groups[1].Value.Trim()}" 2^>nul`) do set "PYHOME=%%i"
if defined PYHOME if exist "%PYHOME%\python.exe" set "PYEXE=%PYHOME%\python.exe"
if not defined PYEXE (
  for /f "delims=" %%i in ('py -3 -c "import sys;print(sys.executable)" 2^>nul') do set "PYEXE=%%i"
)
if not defined PYEXE set "PYEXE=%VENV%\Scripts\python.exe"
set "PYTHONPATH=%VENV%\Lib\site-packages"

rem ---------------------------------------------------------------- music API
if exist "%NAPI%\node_modules\express" goto setup_hosts
if not exist "%NAPI%\app.js" call :clone_napi
if not exist "%NAPI%\app.js" goto setup_hosts
where npm >nul 2>nul
if errorlevel 1 (
  echo [music] Node.js / npm not found - music download disabled.
  goto setup_hosts
)
echo [music] Installing NetEase API dependencies, one time ...
pushd "%NAPI%"
call npm install --omit=dev --ignore-scripts --no-audit --no-fund --registry=https://registry.npmmirror.com
popd

:setup_hosts
rem One-time: map daunrodo.local -> 127.0.0.1 (asks for admin rights if needed).
"%PYEXE%" -m daunrodo.hosts

"%PYEXE%" app.py %*
if errorlevel 1 pause
exit /b 0

rem ---------------------------------------------------------------- helpers
:make_env
echo [1/3] Creating virtual environment ...
where py >nul 2>nul
if errorlevel 1 (
  python -m venv .venv
) else (
  py -3 -m venv .venv
)
if not exist "%VENV%\Scripts\python.exe" (
  echo.
  echo Failed: Python 3 was not found.
  echo Install Python 3.9+ from https://www.python.org/downloads/
  echo and tick "Add Python to PATH", then run this file again.
  pause
  exit /b 1
)
echo [2/3] Installing requests ...
"%VENV%\Scripts\python.exe" -m pip install -q --disable-pip-version-check requests
echo [3/3] Done.
exit /b 0

:clone_napi
where git >nul 2>nul
if errorlevel 1 (
  echo [music] git not found - skipping NetEase API download.
  exit /b 0
)
echo [music] Downloading NetEase API, one time ...
git clone --depth 1 https://github.com/TH911/NeteaseCloudMusicApi "%NAPI%" >nul 2>nul
if not exist "%NAPI%\app.js" (
  echo [music] Download failed - music download disabled.
)
exit /b 0
