# YT Downloader

Ali's portable Windows app: paste a YouTube link, pick a version, download. Python + customtkinter around yt-dlp. Started with `run.bat` (private `.venv`, daily yt-dlp check). `build_exe.bat` builds the exe, the installer (NSIS, `installer\`) and the portable zip into `dist\release\`.

## Map
- `app.py` - the window, queue, lookups, settings, log. `APP_VERSION` here is the only place the version is written.
- `engine.py` - everything yt-dlp: options, file names, version list, `run_job`, the helper process (`JobProcess`), clean-up.
- `appinfo.py` - no window code: What's new from `CHANGELOG.md`, which first-run screen to show, the PyPI engine-version check, the GitHub latest-release check. Repo: `GITHUB_REPO` in `app.py` (github.com/alistotleLB/YT-Downloader). Releases ship `YT-Downloader-Setup.exe` (the README's download button and the app's self-update look for that exact name) and the portable `YT-Downloader-Windows.zip`. Release steps: `docs/DEVELOPING.md`.
- `tests/check_engine.py` - engine checks; `tests/visual.py` - screenshots of the real app.
- Detail: `docs/ARCHITECTURE.md`. Where the work stands: `PROJECT.md`. User-facing changes: `CHANGELOG.md`.

## Rules that break things when missed
- Lookups (`--probe`) and downloads (`--job`) run in helper processes started from `app.py`. Never run yt-dlp in the window's process: Cancel and Quit rely on killing the helper's process tree.
- File names must keep `[%(id)s]` and the height, or yt-dlp skips a "same name" file and the app reports someone else's file as done.
- `ignoreerrors` is on: failures arrive as captured log errors, and `run_job` turns them into Done or Error. Don't remove that check.
- Clean-up only touches names derived from the files the job itself reported (`cleanup_partials`). Never glob a folder more widely.
- No Windows message boxes: use `ConfirmDialog` / `show_crash` / `AboutWindow`.
- `CHANGELOG.md` ships inside the exe (`--add-data` in `build_exe.bat`) and feeds What's new: keep the `## X.Y.Z (date)` / `- **Name:** text` shape, at most 5 items per version.
- Installed copies (an `Uninstall YT Downloader.exe` next to the exe) keep settings and log in `%APPDATA%\YT Downloader`; never write next to an installed exe.
- `settings.json` only gains fields (`tour_seen`, `last_version_seen`); `_persist` must carry them over.

## Testing (quiet: nothing ever takes Ali's screen or keyboard)
- `.venv\Scripts\python.exe tests\check_engine.py` (no internet; `--only <name>`, `--live` adds real YouTube downloads)
- `.venv\Scripts\python.exe tests\visual.py` runs the app on a hidden Windows desktop and saves `dist\visual\*.png`; fails if our window ever becomes the foreground window. `--only 03` for one screen; `--exe` tests the built exe (run `build_exe.bat` first; it uses and then removes `settings.json` and the log in `dist\YT Downloader`).
- `.venv\Scripts\python.exe tests\check_installer.py` installs, updates and removes the real installer on the hidden desktop (temporary folder and AppData); YT Downloader must not be installed on the PC (it refuses if the Installed apps entry, the install folder or a shortcut exists).
- Settings and log in tests go to `YTDL_TEST_DATA_DIR`, never the real files.
- Whenever the look changes, refresh the README pictures in `docs/images/` from real Windows renders of `tests\visual.py`: `20-readme-main` → `main-window.png`, `21-readme-about` → `about.png`, `11-tour-2` → `tour.png`; `icon.png` is `assets/icon.ico` at 128 px. Ali asked for this (2026-12-05).
