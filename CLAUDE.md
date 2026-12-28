# YT Downloader

Ali's portable Windows app: paste a YouTube or TikTok link, pick a version, download. Python + customtkinter around yt-dlp. Started with `run.bat` (private `.venv`, daily yt-dlp check). `build_exe.bat` builds the exe, the installer (NSIS, `installer\`) and the portable zip into `dist\release\`. The app ships `tools\ffmpeg.exe` (git-ignored, version and checksum in `appinfo.FFMPEG`), not the one inside imageio-ffmpeg.

## Map
- `app.py` - the window, queue, lookups, settings, log. `APP_VERSION` here is the only place the version is written.
- `engine.py` - everything yt-dlp: links (YouTube, TikTok), options, file names (`TidyNamePP`), version list, `run_job`, the helper process (`JobProcess`), clean-up.
- `parts.py` - only parts of a video: times, exact cutting and joining (ffmpeg reads just those parts from the site), subtitles of the parts, the timeline's pictures (`Frames`). No window code. The timeline itself is `Timeline` in `app.py`.
- `ahead.py` - reads YouTube's streams ahead for ffmpeg when cutting parts (several pieces at once, crawling ones from YouTube's second server).
- `winjob.py` - the Windows job object that ends helpers and ffmpeg with the app.
- `appinfo.py` - no window code: What's new from `CHANGELOG.md`, which first-run screen to show, the PyPI engine-version check, the GitHub latest-release check. Repo: `GITHUB_REPO` in `app.py` (github.com/alistotleLB/YT-Downloader). Releases ship `YT-Downloader-Setup.exe` (the README's download button and the app's self-update look for that exact name) and the portable `YT-Downloader-Windows.zip`. Release steps: `docs/DEVELOPING.md`.
- `tests/check_engine.py` - engine checks; `tests/check_app.py` - the window's own logic (queue, remembered list, lookups); `tests/visual.py` - screenshots of the real app; `tests/procs.py` - what a process started and whether it still runs.
- Detail: `docs/ARCHITECTURE.md`. Where the work stands: `PROJECT.md`. User-facing changes: `CHANGELOG.md`.

## Rules that break things when missed
- Lookups (`--probe`) and downloads (`--job`) run in helper processes started from `app.py`. Never run yt-dlp in the window's process: Cancel and Quit rely on killing the helper's process tree.
- While downloading, file names must keep the video's ID and the download's own code (`Options.tag`) in the bracket, and the height: that is what keeps two downloads, and yt-dlp's "same name" skip, apart. Every new `Job` gets `opts.tag = engine.new_tag()`; Resume and Try again of a failed row keep it. Only the last step (`TidyNamePP`, after the file is complete) removes the bracket, and it never replaces an existing file ("Name (2).mp4").
- A job with `Options.parts` is made by `engine.cut_parts` in the helper: it can be cancelled, never paused, and `Options.parts` must never be dropped silently (the whole video would be downloaded instead). Its unfinished files carry the download's code, like any other.
- Buttons don't take the keyboard focus: anything that uses the typed Start/End times calls `_take_times()` first.
- `ignoreerrors` is on: failures arrive as captured log errors, and `run_job` turns them into Done or Error. Don't remove that check.
- Never look for a process by its name in tests: other programs on this PC use ffmpeg too. Use `tests/procs.py` with the helper's own process ID (it also compares start times: Windows reuses IDs).
- Clean-up (`cleanup_tag`) only touches names with this download's own code in the bracket and an ending a download makes. Never glob a folder more widely. Unfinished rows of 1.9.0 or older start from the beginning (`engine.start_afresh`); don't try to carry their files over.
- Start helpers only with `engine.start_helper` (they end with the app); the update installer and Explorer only with plain `subprocess.Popen` (they must outlive it).
- `installer\YT Downloader.nsi` swaps versions by renaming, exe out first and in last. Don't write into the live folder before the swap.
- No Windows message boxes: use `ConfirmDialog` / `show_crash` / `AboutWindow`.
- `CHANGELOG.md` ships inside the exe (`--add-data` in `build_exe.bat`) and feeds What's new: keep the `## X.Y.Z (date)` / `- **Name:** text` shape, at most 5 items per version.
- Installed copies (an `Uninstall YT Downloader.exe` next to the exe) keep settings and log in `%APPDATA%\YT Downloader`; never write next to an installed exe.
- `settings.json` only gains fields (`tour_seen`, `last_version_seen`, `updated_from`); `_persist` must carry them over.

## Testing
- `.venv\Scripts\python.exe tests\check_engine.py` (no internet; `--only <name>`, `--live` adds real YouTube and TikTok downloads)
- `.venv\Scripts\python.exe tests\check_app.py` (no internet, downloads are stand-ins; `--only <name>`; `--app <folder>` runs it on another copy, e.g. older code, to prove a check catches its bug)
- `.venv\Scripts\python.exe tests\visual.py` runs the real app in visible, full-size windows that open behind Ali's windows without the keyboard (`YTDL_TEST_BEHIND`, `open_behind()` in `app.py`; route any new `lift`/`focus_force` through `raise_window`) and saves `dist\visual\*.png`; fails if our window ever becomes the foreground window. `--quiet` uses a hidden Windows desktop instead. `--only 03` for one screen; `--screens` for six screen sizes; `--exe` tests the built exe (run `build_exe.bat` first; it works on a temporary copy).
- `.venv\Scripts\python.exe tests\check_installer.py` installs, updates, breaks off and removes a test installer of its own (other name, entry, shortcuts and folder) on the hidden desktop, so it can run while YT Downloader is installed. `--only <name>` for one check; `--real` uses the app built in `dist\YT Downloader`.
- Settings and log in tests go to `YTDL_TEST_DATA_DIR`, never the real files.
- Whenever the look changes, refresh the README pictures in `docs/images/` from real Windows renders of `tests\visual.py`: `20-readme-main` → `main-window.png`, `21-readme-about` → `about.png`, `11-tour-2` → `tour.png`; `icon.png` is `assets/icon.ico` at 128 px. Ali asked for this (2026-12-05).
