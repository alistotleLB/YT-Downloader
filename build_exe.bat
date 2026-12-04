@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "VENV=%~dp0.venv"

if not exist "%VENV%\Scripts\python.exe" (
  echo Run run.bat once first so the .venv environment exists, then run this again.
  pause
  exit /b 1
)

echo Updating the download engine and PyInstaller ...
"%VENV%\Scripts\python.exe" -m pip install -U -q "yt-dlp[default]" deno pyinstaller
if errorlevel 1 goto fail
for /f "delims=" %%v in ('call "%VENV%\Scripts\python.exe" -c "import yt_dlp; print(yt_dlp.version.__version__)"') do set "YTV=%%v"
echo Bundling yt-dlp %YTV%

echo Building "YT Downloader.exe" (a few minutes) ...
"%VENV%\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed ^
  --name "YT Downloader" --icon "assets\icon.ico" ^
  --add-data "assets;assets" --add-data "CHANGELOG.md;." ^
  --collect-all customtkinter --collect-all yt_dlp_ejs --collect-all imageio_ffmpeg ^
  --collect-submodules yt_dlp ^
  app.py
if errorlevel 1 goto fail

echo Copying the JavaScript runtime (deno) next to the exe ...
copy /y "%VENV%\Scripts\deno.exe" "dist\YT Downloader\deno.exe" >nul
if errorlevel 1 goto fail_deno
"dist\YT Downloader\deno.exe" --version >nul 2>&1
if errorlevel 1 goto fail_deno

echo.
echo  Built: dist\YT Downloader\YT Downloader.exe  (yt-dlp %YTV%)
echo  Keep the whole "YT Downloader" folder together. To update yt-dlp later, run this script again.
pause
exit /b 0

:fail_deno
echo The JavaScript runtime (deno.exe) could not be copied next to the exe, or it won't start.
echo Without it YouTube only offers low quality. Run run.bat once, then try again.
pause
exit /b 1

:fail
echo Build failed - see messages above.
pause
exit /b 1
