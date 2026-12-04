# YT Downloader: where things stand

**Version 1.4.0** (2026-12-04). Under git since the 2026-12-04 audit; no GitHub repo yet.

## Done
- Technical audit (2026-12-04, second opinion from Codex Astra). Every finding is fixed:
  - Batch A (1.3.1): file naming, playlists, subtitles, fallback picks, error wording.
  - 1.4.0: downloads in a helper process (Cancel and Quit work at any moment, with clean-up), quit confirmation, lookup race, threaded Engine check, preview pictures off the window thread and size-capped, settings saved safely with a version field, pinned window libraries, `run.bat` and `build_exe.bat` fixes, row errors wrap.
- Checks: `tests/check_engine.py` (16 offline checks plus `--live`), `tests/visual.py` (quiet screenshots).

## Not done yet (Ali's standing rules; each needs his input first)
- **About window** with icon, version, update status, "Check for updates", What's new, GitHub link and "Created by Ali Chehade Farhat". Needs the GitHub repo name.
- **What's new dialog** after an update, built from `CHANGELOG.md`.
- **First-run tour** (3 to 5 steps).
- **Updates Ali can see:** the app relies on `run.bat`'s daily check plus the footer button. It has no in-app update status.
- These are new screens: they start with three Astra mockup directions for Ali to choose from.
- The `.exe` build (`build_exe.bat`) was not rebuilt or tested after 1.4.0.

## Notes
- The project folder moved from `Desktop\My Software\` to `Desktop\My Software - Workspace\`. The `.venv` still works (checked); its `pip.exe` launchers point at the old path, which is harmless because the scripts use `python -m pip`.
- The log records the links you download; check before sending it to someone.
