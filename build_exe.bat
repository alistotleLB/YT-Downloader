@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "VENV=%~dp0.venv"

if not exist "%VENV%\Scripts\python.exe" (
  echo Run run.bat once first so the .venv environment exists, then run this again.
  pause
  exit /b 1
)

echo Installing PyInstaller ...
"%VENV%\Scripts\python.exe" -m pip install -U -q pyinstaller
if errorlevel 1 goto fail

echo Building "YT Downloader.exe" (a few minutes) ...
"%VENV%\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed ^
  --name "YT Downloader" --icon "assets\icon.ico" ^
  --add-data "assets;assets" ^
  --collect-all customtkinter --collect-all yt_dlp_ejs --collect-all imageio_ffmpeg ^
  --collect-submodules yt_dlp ^
  app.py
if errorlevel 1 goto fail

echo Copying the JavaScript runtime (deno) next to the exe ...
copy /y "%VENV%\Scripts\deno.exe" "dist\YT Downloader\deno.exe" >nul

echo.
echo  Built: dist\YT Downloader\YT Downloader.exe
echo  Keep the whole "YT Downloader" folder together. To update yt-dlp later, run this script again.
pause
exit /b 0

:fail
echo Build failed - see messages above.
pause
exit /b 1
