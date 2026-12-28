# Developing YT Downloader

Python 3 + [CustomTkinter](https://github.com/TomSchimansky/CustomTkinter) around [yt-dlp](https://github.com/yt-dlp/yt-dlp). How the pieces fit together is in [ARCHITECTURE.md](ARCHITECTURE.md).

## Run from source

Double-click `run.bat`. The first time it creates a private `.venv` and installs everything from `requirements.txt` (yt-dlp, ffmpeg via imageio-ffmpeg, which is only used while there is no `tools\ffmpeg.exe`, the Deno JavaScript runtime YouTube needs). After that, it checks for a newer yt-dlp once a day before starting. It needs 64-bit Python 3.11 or newer; if there is none it offers to install it with winget.

Every start checks that both launchers, a suitable Python and every package at its pinned version are there and load (`appinfo.py setup-check`), and completes, repairs or remakes what isn't; a whole environment is left alone, so this also works without internet. While `run.bat` or the app's **Update engine** changes `.venv`, it holds `.venv.lock` beside it, and the other one waits or says so. In a folder that can't be written to, `run.bat` changes nothing and only starts an environment that already loads.

## Build the Windows app

Run `build_exe.bat` (after `run.bat` has created `.venv`; needs [NSIS](https://nsis.sourceforge.io): `winget install NSIS.NSIS`, and ffmpeg as `tools\ffmpeg.exe`: `bin\ffmpeg.exe` out of [ffmpeg-9.1-essentials_build.7z](https://github.com/GyanD/codexffmpeg/releases/tag/9.1); the build stops if it is another one, see `FFMPEG` in `appinfo.py`). It updates the engine (yt-dlp and deno, newest), uses the one PyInstaller version named in the script, stops if the window libraries differ from `requirements.txt`, writes the exact versions of everything that went in to `dist\release\versions.txt`, bundles everything with PyInstaller into `dist\YT Downloader\`, copies `deno.exe` next to the exe and `ffmpeg.exe` into `_internal` and checks they start, then builds into `dist\release\`:

- `YT-Downloader-Setup.exe`, the installer (`installer\YT Downloader.nsi`; its pictures are drawn by `installer\prepare.py` in the app's colours). Per-user, no admin, into `%LOCALAPPDATA%\Programs\YT Downloader`, with Start menu and desktop shortcuts and an Installed apps entry. `/UPDATE` is what the app's "Restart to update" uses.
- `YT-Downloader-Windows.zip`, the portable copy (the folder inside).

`build_exe.bat nopause` skips the final "press a key".

## Checks

None of them takes the keyboard or comes to the front: the screenshot test's windows open behind yours, and the installer test runs on a hidden desktop.

```powershell
.venv\Scripts\python.exe tests\check_engine.py
```
Offline checks of file names, options, error wording, clean-up, the download helper process, What's new and first-run logic, the app's own update, and `run.bat` and `build_exe.bat` with stand-ins for Python, pip, winget and NSIS. `--only <name>` runs one; `--live` adds real downloads from YouTube and TikTok.

```powershell
.venv\Scripts\python.exe tests\check_app.py
```
Runs the real window with stand-in downloads (nothing goes online) and checks the queue, Cancel and Resume, the remembered list, settings, lookups, the app and engine updates and What's new. `--only <name>` runs one.

```powershell
.venv\Scripts\python.exe tests\visual.py
```
Runs the real window and saves screenshots to `dist\visual\`. Its windows are visible and full size but open behind your windows, so you can keep working. Fails if a window of ours ever becomes the foreground window. `--only 03` takes one screen; `--exe` tests the built exe (fresh install, second start, first start after an update); `--quiet` runs on a hidden Windows desktop instead. Use `--exe --quiet` for the built exe: when it opens behind, Windows still makes its first window the active one for a moment.

```powershell
.venv\Scripts\python.exe tests\check_installer.py
```
Runs a test installer on the hidden desktop, with a name, entry, shortcuts and folder of its own, so it can run while YT Downloader is installed: installs, updates (also broken off halfway) and removes it, and checks nothing is lost or left. `--real` does it with the app built in `dist\YT Downloader`.

## Releasing

1. Raise `APP_VERSION` in `app.py` (the only place it's written) and add a `CHANGELOG.md` section in the same shape as the others: `## X.Y.Z (date)` and at most five `- **Name:** what it does for you` lines. The app's What's new is built from it.
2. Run `check_engine.py --live`, `check_app.py`, `visual.py` and `build_exe.bat`, then `tests\visual.py --exe --quiet` and `tests\check_installer.py`, also with `--real`.
3. Write `docs\releases\X.Y.Z.md` (its "## What's new" items are what the app shows before updating), tag `vX.Y.Z` (exactly that shape, on a commit whose `CHANGELOG.md` has the X.Y.Z section: before updating, the app reads What's new from that file) and publish a GitHub release with both files from `dist\release\`. Installed copies check the download against the size and SHA-256 GitHub lists for the file. Installed copies find `YT-Downloader-Setup.exe` on the latest release, download it in the background and offer "Restart to update"; keep that exact file name.
