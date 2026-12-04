# Developing YT Downloader

Python 3 + [CustomTkinter](https://github.com/TomSchimansky/CustomTkinter) around [yt-dlp](https://github.com/yt-dlp/yt-dlp). How the pieces fit together is in [ARCHITECTURE.md](ARCHITECTURE.md).

## Run from source

Double-click `run.bat`. The first time it creates a private `.venv` and installs everything from `requirements.txt` (yt-dlp, ffmpeg via imageio-ffmpeg, the Deno JavaScript runtime YouTube needs). After that, it checks for a newer yt-dlp once a day before starting. If Python is missing it offers to install it with winget.

## Build the Windows app

Run `build_exe.bat` (after `run.bat` has created `.venv`). It updates the engine, bundles everything with PyInstaller into `dist\YT Downloader\`, copies `deno.exe` next to the exe and checks it starts. Zip that folder for a release (`YT-Downloader-Windows.zip`, with the folder inside).

## Checks

All of them run quietly: no window ever comes to the front.

```powershell
.venv\Scripts\python.exe tests\check_engine.py
```
Offline checks of file names, options, error wording, clean-up, the download helper process, What's new and first-run logic. `--only <name>` runs one; `--live` adds two real downloads from YouTube.

```powershell
.venv\Scripts\python.exe tests\visual.py
```
Runs the real window on a hidden Windows desktop and saves screenshots to `dist\visual\`. Fails if a window of ours ever becomes the foreground window. `--only 03` takes one screen; `--exe` tests the built exe (fresh install, second start, first start after an update).

## Releasing

1. Raise `APP_VERSION` in `app.py` (the only place it's written) and add a `CHANGELOG.md` section in the same shape as the others: `## X.Y.Z (date)` and at most five `- **Name:** what it does for you` lines. The app's What's new is built from it.
2. Run both checks and `build_exe.bat`, then `tests\visual.py --exe`.
3. Zip `dist\YT Downloader` as `YT-Downloader-Windows.zip`, tag `vX.Y.Z` and publish a GitHub release with that file. The app's About window compares its version with the latest release's tag.
