# YT Downloader

Ali's portable Windows app: paste a YouTube link, pick a version, download. Python + customtkinter around yt-dlp. Started with `run.bat` (private `.venv`, daily yt-dlp check); optional exe via `build_exe.bat`.

## Map
- `app.py` - the window, queue, lookups, settings, log. `APP_VERSION` here is the only place the version is written.
- `engine.py` - everything yt-dlp: options, file names, version list, `run_job`, the helper process (`JobProcess`), clean-up.
- `tests/check_engine.py` - engine checks; `tests/visual.py` - screenshots of the real app.
- Detail: `docs/ARCHITECTURE.md`. Where the work stands: `PROJECT.md`. User-facing changes: `CHANGELOG.md`.

## Rules that break things when missed
- Lookups (`--probe`) and downloads (`--job`) run in helper processes started from `app.py`. Never run yt-dlp in the window's process: Cancel and Quit rely on killing the helper's process tree.
- File names must keep `[%(id)s]` and the height, or yt-dlp skips a "same name" file and the app reports someone else's file as done.
- `ignoreerrors` is on: failures arrive as captured log errors, and `run_job` turns them into Done or Error. Don't remove that check.
- Clean-up only touches names derived from the files the job itself reported (`cleanup_partials`). Never glob a folder more widely.
- No Windows message boxes: use `ConfirmDialog` / `show_crash`.

## Testing (quiet: nothing ever takes Ali's screen or keyboard)
- `.venv\Scripts\python.exe tests\check_engine.py` (no internet; `--only <name>`, `--live` adds real YouTube downloads)
- `.venv\Scripts\python.exe tests\visual.py` runs the app on a hidden Windows desktop and saves `dist\visual\*.png`; fails if our window ever becomes the foreground window. `--only 03` for one screen.
- Settings and log in tests go to `YTDL_TEST_DATA_DIR`, never the real files.
