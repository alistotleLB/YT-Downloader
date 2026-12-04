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

echo Building the installer ...
set "NSIS=%ProgramFiles(x86)%\NSIS\makensis.exe"
if not exist "%NSIS%" set "NSIS=%ProgramFiles%\NSIS\makensis.exe"
if not exist "%NSIS%" goto fail_nsis
set "APPV="
for /f "delims=" %%v in ('call "%VENV%\Scripts\python.exe" installer\prepare.py "%~dp0build\installer"') do set "APPV=%%v"
if not defined APPV goto fail
if not exist "dist\release" mkdir "dist\release"
"%NSIS%" /V2 /DVERSION=%APPV% "/DROOT=%~dp0." "/DART=%~dp0build\installer" "/DOUT=%~dp0dist\release\YT-Downloader-Setup.exe" "installer\YT Downloader.nsi"
if errorlevel 1 goto fail

echo Zipping the portable copy ...
if exist "dist\release\YT-Downloader-Windows.zip" del "dist\release\YT-Downloader-Windows.zip"
powershell -NoProfile -Command "Compress-Archive -Path 'dist\YT Downloader' -DestinationPath 'dist\release\YT-Downloader-Windows.zip'"
if errorlevel 1 goto fail

echo.
echo  Built YT Downloader %APPV% (yt-dlp %YTV%):
echo    dist\release\YT-Downloader-Setup.exe     the installer
echo    dist\release\YT-Downloader-Windows.zip   the portable copy
echo    dist\YT Downloader\                      the app folder itself
if /i not "%~1"=="nopause" pause
exit /b 0

:fail_nsis
echo NSIS (makensis.exe) was not found. Install it with:  winget install NSIS.NSIS
if /i not "%~1"=="nopause" pause
exit /b 1

:fail_deno
echo The JavaScript runtime (deno.exe) could not be copied next to the exe, or it won't start.
echo Without it YouTube only offers low quality. Run run.bat once, then try again.
if /i not "%~1"=="nopause" pause
exit /b 1

:fail
echo Build failed - see messages above.
if /i not "%~1"=="nopause" pause
exit /b 1
