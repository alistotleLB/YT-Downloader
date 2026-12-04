@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "VENV=%~dp0.venv"

if exist "%VENV%\Scripts\pythonw.exe" goto have_venv

title YT Downloader - first-time setup
echo.
echo  YT Downloader - first-time setup (about a minute, needs internet)
echo  ----------------------------------------------------------------
set "PY="
py -3 --version >nul 2>&1 && set "PY=py -3"
if not defined PY python --version >nul 2>&1 && set "PY=python"
if not defined PY goto no_python

echo Creating private Python environment in .venv ...
%PY% -m venv "%VENV%"
if errorlevel 1 goto fail
echo Installing yt-dlp, ffmpeg and the interface libraries ...
"%VENV%\Scripts\python.exe" -m pip install --upgrade pip -q
"%VENV%\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 goto fail
>"%VENV%\.updated" echo %date%
goto launch

:have_venv
set "STAMP="
if exist "%VENV%\.updated" set /p STAMP=<"%VENV%\.updated"
if "%STAMP%"=="%date%" goto launch
echo Checking for yt-dlp updates (YouTube changes often) ...
rem Only the download engine updates by itself; the window libraries stay at the versions in requirements.txt.
"%VENV%\Scripts\python.exe" -m pip install -U -q --timeout 10 --retries 1 "yt-dlp[default]" deno
if errorlevel 1 (
  echo Couldn't update right now - no internet? Starting with the current version.
  goto launch
)
>"%VENV%\.updated" echo %date%

:launch
start "" "%VENV%\Scripts\pythonw.exe" "%~dp0app.py"
exit /b 0

:no_python
echo.
echo  Python 3 was not found on this PC.
where winget >nul 2>&1
if errorlevel 1 goto manual_python
echo  Installing Python 3.12 with winget ...
winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
echo.
echo  Done. Close this window, then double-click run.bat again.
pause
exit /b 0

:manual_python
echo  Install Python 3.12 from https://www.python.org/downloads/
echo  (tick "Add python.exe to PATH"), then double-click run.bat again.
pause
exit /b 1

:fail
echo.
echo  Setup failed - see the messages above. Fix the problem (usually internet access)
echo  and run run.bat again. If it keeps failing, delete the .venv folder first.
pause
exit /b 1
