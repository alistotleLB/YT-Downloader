@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "VENV=%~dp0.venv"
set "VPY=%VENV%\Scripts\python.exe"
set "REQ=%~dp0requirements.txt"
rem A copy of requirements.txt, written only when everything in it is installed and loads.
set "MARK=%VENV%\setup-done.txt"
set "CHECK=%~dp0appinfo.py"
set "PYOK=import sys,struct;sys.exit(not(sys.version_info[:2]>=(3,11)and struct.calcsize('P')==8))"

if not exist "%VPY%" goto setup
"%VPY%" -c "" >nul 2>&1 || goto setup
fc /b "%REQ%" "%MARK%" >nul 2>&1 && goto daily
rem No note (set up by 1.9.0, or stopped halfway) or requirements.txt changed: look at what is there.
"%VPY%" "%CHECK%" setup-check "%REQ%" >nul 2>&1 || goto setup
copy /y "%REQ%" "%MARK%" >nul
goto daily

:setup
title YT Downloader - setup
echo.
echo  YT Downloader - setup (about a minute, needs internet)
echo  ------------------------------------------------------
rem An environment on a suitable Python that still runs is completed; anything else is made again.
if exist "%VPY%" "%VPY%" -c "%PYOK%" >nul 2>&1 && goto install
set "PY="
py -3 -c "%PYOK%" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "%PYOK%" >nul 2>&1 && set "PY=python"
if defined PY goto make_venv
set "WHY=Python was not found on this PC."
set "OLD=YT Downloader needs 64-bit Python 3.11 or newer. The Python on this PC is older or 32-bit."
py -3 --version >nul 2>&1 && set "WHY=%OLD%"
python --version >nul 2>&1 && set "WHY=%OLD%"
goto no_python

:make_venv
echo Creating private Python environment in .venv ...
%PY% -m venv --clear "%VENV%" || goto fail

:install
echo Installing yt-dlp, ffmpeg and the interface libraries ...
del "%MARK%" >nul 2>&1
"%VPY%" -m pip install --upgrade pip -q --timeout 15 --retries 2
"%VPY%" -m pip install --timeout 15 --retries 2 -r "%REQ%" || goto install_failed
"%VPY%" "%CHECK%" setup-check "%REQ%" || goto install_failed
>"%VENV%\.updated" echo %date%
copy /y "%REQ%" "%MARK%" >nul
goto launch

:install_failed
rem New versions that can't be installed right now don't stop an app that still loads.
"%VPY%" "%CHECK%" setup-check "%REQ%" imports >nul 2>&1 || goto fail
echo Couldn't install everything right now - no internet? Starting with what is there.
goto launch

:daily
set "STAMP="
if exist "%VENV%\.updated" set /p STAMP=<"%VENV%\.updated"
if "%STAMP%"=="%date%" goto launch
echo Checking for yt-dlp updates (YouTube changes often) ...
rem Without the note, an update that is stopped halfway is noticed at the next start.
del "%MARK%" >nul 2>&1
rem Only the download engine updates by itself; the window libraries stay at the versions in requirements.txt.
set "UPDATED=yes"
"%VPY%" -m pip install -U -q --timeout 10 --retries 1 "yt-dlp[default]" deno || set "UPDATED="
"%VPY%" "%CHECK%" setup-check "%REQ%" >nul 2>&1 || goto setup
copy /y "%REQ%" "%MARK%" >nul
if not defined UPDATED goto not_updated
>"%VENV%\.updated" echo %date%
goto launch

:not_updated
echo Couldn't update right now - no internet? Starting with the current version.

:launch
start "" "%VENV%\Scripts\pythonw.exe" "%~dp0app.py"
exit /b 0

:no_python
echo.
echo  %WHY%
where winget >nul 2>&1 || goto manual_python
echo  Installing Python 3.12 with winget ...
winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements || goto winget_failed
echo.
echo  Done. Close this window, then double-click run.bat again.
pause
exit /b 0

:winget_failed
echo.
echo  winget couldn't install Python.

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
