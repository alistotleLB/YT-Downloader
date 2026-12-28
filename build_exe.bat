@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "VENV=%~dp0.venv"

if not exist "%VENV%\Scripts\python.exe" (
  echo Run run.bat once first so the .venv environment exists, then run this again.
  pause
  exit /b 1
)

echo Updating the download engine ...
"%VENV%\Scripts\python.exe" -m pip install -U -q "yt-dlp[default]" deno
if errorlevel 1 goto fail
rem PyInstaller stays at one version, so the same source gives the same app. Raise it by hand after testing.
"%VENV%\Scripts\python.exe" -m pip install -q "pyinstaller==6.22.3"
if errorlevel 1 goto fail
rem The window libraries must be the ones requirements.txt names.
"%VENV%\Scripts\python.exe" appinfo.py setup-check requirements.txt
if errorlevel 1 goto fail_libs
rem The app ships this ffmpeg, not the older one inside imageio-ffmpeg.
"%VENV%\Scripts\python.exe" appinfo.py ffmpeg-check "tools\ffmpeg.exe"
if errorlevel 1 goto fail
for /f "delims=" %%v in ('call "%VENV%\Scripts\python.exe" -c "import yt_dlp; print(yt_dlp.version.__version__)"') do set "YTV=%%v"
echo Bundling yt-dlp %YTV%

echo Building "YT Downloader.exe" (a few minutes) ...
"%VENV%\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed ^
  --name "YT Downloader" --icon "assets\icon.ico" ^
  --add-data "assets;assets" --add-data "CHANGELOG.md;." ^
  --collect-all customtkinter --collect-all yt_dlp_ejs --exclude-module imageio_ffmpeg ^
  --collect-submodules yt_dlp ^
  app.py
if errorlevel 1 goto fail

echo Copying the JavaScript runtime (deno) next to the exe ...
copy /y "%VENV%\Scripts\deno.exe" "dist\YT Downloader\deno.exe" >nul
if errorlevel 1 goto fail_deno
"dist\YT Downloader\deno.exe" --version >nul 2>&1
if errorlevel 1 goto fail_deno
rem In _internal: the installer takes that folder as a whole.
copy /y "tools\ffmpeg.exe" "dist\YT Downloader\_internal\ffmpeg.exe" >nul
if errorlevel 1 goto fail
"dist\YT Downloader\_internal\ffmpeg.exe" -version >nul 2>&1
if errorlevel 1 goto fail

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

echo Writing down what went into this build ...
set "VERSIONS=dist\release\versions.txt"
>"%VERSIONS%" echo YT Downloader %APPV%, built %date%
>>"%VERSIONS%" "%VENV%\Scripts\python.exe" -c "import platform; print('Python', platform.python_version(), platform.architecture()[0])"
if errorlevel 1 goto fail
>>"%VERSIONS%" "dist\YT Downloader\deno.exe" --version
"dist\YT Downloader\_internal\ffmpeg.exe" -version | findstr /b /c:"ffmpeg version" >>"%VERSIONS%"
if errorlevel 1 goto fail
<nul set /p "=NSIS " >>"%VERSIONS%"
"%NSIS%" /VERSION >>"%VERSIONS%"
>>"%VERSIONS%" echo.
>>"%VERSIONS%" echo.
>>"%VERSIONS%" echo Python packages:
"%VENV%\Scripts\python.exe" -m pip list --format=freeze --disable-pip-version-check >>"%VERSIONS%"
if errorlevel 1 goto fail

echo.
echo  Built YT Downloader %APPV% (yt-dlp %YTV%):
echo    dist\release\YT-Downloader-Setup.exe     the installer
echo    dist\release\YT-Downloader-Windows.zip   the portable copy
echo    dist\YT Downloader\                      the app folder itself
echo    dist\release\versions.txt                the versions that went in
if /i not "%~1"=="nopause" pause
exit /b 0

:fail_libs
echo The window libraries differ from requirements.txt (see above). Run run.bat once, then try again.
if /i not "%~1"=="nopause" pause
exit /b 1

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
