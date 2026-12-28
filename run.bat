@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "VENV=%~dp0.venv"
set "VPY=%VENV%\Scripts\python.exe"
set "PYW=%VENV%\Scripts\pythonw.exe"
set "REQ=%~dp0requirements.txt"
set "CHECK=%~dp0appinfo.py"
set "PYOK=import sys,struct;sys.exit(not(sys.version_info[:2]>=(3,11)and struct.calcsize('P')==8))"
rem Held while .venv is checked, set up or updated, also by the app's "Update engine": never two at once.
set "LOCK=%~dp0.venv.lock"
set "TRIES=0"

:lock
set "NEXT="
2>nul (>>"%LOCK%" break) && call :prepare 9>"%LOCK%"
if defined NEXT goto %NEXT%
rem Not got. Either someone else holds it, or nothing can be written in this folder at all.
set "PROBE=%LOCK%.%RANDOM%"
2>nul (>"%PROBE%" break) || goto read_only
del "%PROBE%" >nul 2>&1
set /a TRIES+=1
if %TRIES% GEQ 150 goto busy
if %TRIES% EQU 1 echo Waiting for another YT Downloader setup or update to finish ...
ping -n 3 127.0.0.1 >nul
goto lock

:launch
start "" "%PYW%" "%~dp0app.py"
exit /b 0

rem Nothing can be changed here, so nothing is: an environment that loads is started as it is.
:read_only
"%VPY%" -c "%PYOK%" >nul 2>&1 || goto read_only_fail
"%VPY%" "%CHECK%" setup-check "%REQ%" imports >nul 2>&1 || goto read_only_fail
if exist "%PYW%" goto launch

:read_only_fail
echo.
echo  YT Downloader can't set itself up: this folder can't be written to.
echo  Move it to a folder of your own (Documents, for example) and run run.bat again.
pause
exit /b 1

rem ---- with the lock held: ends by naming what to do next in NEXT ----
:prepare
rem Everything must be there and load: both launchers, a suitable Python, every package at its pinned version.
if not exist "%PYW%" goto setup
"%VPY%" -c "%PYOK%" >nul 2>&1 || goto setup
"%VPY%" "%CHECK%" setup-check "%REQ%" >nul 2>&1 || goto setup

:daily
set "STAMP="
if exist "%VENV%\.updated" set /p STAMP=<"%VENV%\.updated"
if "%STAMP%"=="%date%" goto ready
echo Checking for yt-dlp updates (YouTube changes often) ...
rem Only the download engine updates by itself; the window libraries stay at the versions in requirements.txt.
set "UPDATED=yes"
"%VPY%" -m pip install -U -q --timeout 10 --retries 1 "yt-dlp[default]" deno || set "UPDATED="
"%VPY%" "%CHECK%" setup-check "%REQ%" >nul 2>&1 || goto setup
if not defined UPDATED goto not_updated
>"%VENV%\.updated" echo %date%
goto ready

:not_updated
echo Couldn't update right now - no internet? Starting with the current version.

:ready
set "NEXT=launch"
exit /b

:setup
title YT Downloader - setup
echo.
echo  YT Downloader - setup (about a minute, needs internet)
echo  ------------------------------------------------------
rem An environment with both launchers, a suitable Python and a working pip is completed; else it is made again.
if not exist "%PYW%" goto find_python
"%VPY%" -c "%PYOK%" >nul 2>&1 || goto find_python
"%VPY%" -m pip --version >nul 2>&1 && goto install
"%VPY%" -m ensurepip --upgrade >nul 2>&1 && goto install

:find_python
set "PY="
py -3 -c "%PYOK%" >nul 2>&1 && set "PY=py -3"
if not defined PY python -c "%PYOK%" >nul 2>&1 && set "PY=python"
if defined PY goto make_venv
set "WHY=Python was not found on this PC."
set "OLD=YT Downloader needs 64-bit Python 3.11 or newer. The Python on this PC is older or 32-bit."
py -3 --version >nul 2>&1 && set "WHY=%OLD%"
python --version >nul 2>&1 && set "WHY=%OLD%"
set "NEXT=no_python"
exit /b

:make_venv
echo Creating private Python environment in .venv ...
%PY% -m venv --clear "%VENV%" || goto failed

:install
echo Installing yt-dlp, ffmpeg and the interface libraries ...
"%VPY%" -m pip install --upgrade pip -q --timeout 15 --retries 2
"%VPY%" -m pip install --timeout 15 --retries 2 -r "%REQ%" || goto install_failed
"%VPY%" "%CHECK%" setup-check "%REQ%" >nul 2>&1 && goto installed
rem A package with damaged or missing files still looks installed to pip: put all of them in afresh.
echo Repairing damaged files ...
"%VPY%" -m pip install --timeout 15 --retries 2 --force-reinstall -r "%REQ%" || goto install_failed
"%VPY%" "%CHECK%" setup-check "%REQ%" || goto install_failed

:installed
>"%VENV%\.updated" echo %date%
goto ready

:install_failed
rem New versions that can't be installed right now don't stop an app that still loads.
"%VPY%" "%CHECK%" setup-check "%REQ%" imports >nul 2>&1 || goto failed
echo Couldn't install everything right now - no internet? Starting with what is there.
goto ready

:failed
set "NEXT=fail"
exit /b

rem ---- without the lock ----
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

:busy
echo.
echo  Another setup or update of YT Downloader is still running. Close it, then double-click run.bat again.
pause
exit /b 1

:fail
echo.
echo  Setup failed - see the messages above. Fix the problem (usually internet access)
echo  and run run.bat again. If it keeps failing, delete the .venv folder first.
pause
exit /b 1
