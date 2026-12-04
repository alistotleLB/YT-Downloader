# YT Downloader: where things stand

**Version 1.6.0** (2026-12-04). Public repo github.com/alistotleLB/YT-Downloader.

## Design direction
Inherited dark tool look (from `app.py` tokens): near-black navy surfaces (#0E1016 / #161A24 / #1C2130, borders #262C3C), one blue accent #5B8CFF for actions and selection, green / amber / red only for status; Segoe UI; rounded 10–16 px cards; one column in task order (link → preview → options → Download → queue); signature element: the preview card with the video's real version list.

## Done
- Technical audit (2026-12-04, second opinion from Codex Astra). Every finding is fixed:
  - Batch A (1.3.1): file naming, playlists, subtitles, fallback picks, error wording.
  - 1.4.0: downloads in a helper process (Cancel and Quit work at any moment, with clean-up), quit confirmation, lookup race, threaded Engine check, preview pictures off the window thread and size-capped, settings saved safely with a version field, pinned window libraries, `run.bat` and `build_exe.bat` fixes, row errors wrap.
- Checks: `tests/check_engine.py` (19 offline checks plus `--live`), `tests/visual.py` (quiet screenshots, 24 screens, plus `--exe` for the built app).
- 1.5.0, the screens Ali's standing rules require, in direction C "Engine status up front" (mockups in `docs/mockups/`, chosen 2026-12-04):
  - Footer status strip: a coloured dot plus words for the engine (checking, up to date, update available, updating, updated, failed, couldn't check). Clicking it opens About.
  - About window (720 x 580): icon, name, version, "Take the tour again" and "Created by Ali Chehade Farhat" on the left; Engine card (installed vs latest, Check for updates, Update engine) and What's new for every version on the right.
  - What's new: About opens by itself the first time a new version starts (button "Got it"), never on a fresh install.
  - First-run tour: 4 steps in a card inside the Downloads area, with a blue ring on the real control; Skip, Back, Next/Done; Esc skips.

## Published (2026-12-04)
- Public repo github.com/alistotleLB/YT-Downloader (MIT, Ali's choice), README with screenshots from `tests/visual.py` (20, 21, 11), release v1.5.0 with `YT-Downloader-Windows.zip`.
- About checks GitHub's latest release at start: "This is the newest version" / "Version X is out" with a "Get X" button that opens the release page; the footer adds "New version X — see About".

## 1.6.0: installable app (2026-12-04)
- NSIS installer `YT-Downloader-Setup.exe` (`installer\`), built by `build_exe.bat` with the portable zip into `dist\release\`. Per-user into `%LOCALAPPDATA%\Programs\YT Downloader`, no admin, Start menu + desktop shortcuts, Installed apps entry, skinned in the app's navy/blue with drawn sidebar and header pictures, finishes with "Open YT Downloader". Uninstall keeps settings and downloads.
- Installed copies keep settings and log in `%APPDATA%\YT Downloader`.
- Self-update for installed copies: downloads the new installer in the background, About shows progress, "Restart to update" and "See what's new" (from the release notes). The portable zip says it doesn't update itself.
- `tests\check_installer.py`: install, open, update while open, remove, all on the hidden desktop.

## Not done yet
- The exe isn't code-signed (SmartScreen warning on first start, explained in the README).

## Fixed after the 1.5.0 build (same day)
- Preview text (title, messages, "Available") now wraps to the window's real width, so nothing is cut off in the smallest window.
- During the tour an empty Downloads list is hidden (it only showed a stray scrollbar).
- `build_exe.bat` printed the bundled yt-dlp version as blank (quoted path with spaces in `for /f`); fixed with `call`.
- The exe was rebuilt (yt-dlp 2026.11.23) and is tested by `tests\visual.py --exe`: fresh install shows the tour, second start shows nothing, a start after an update shows What's new from the bundled `CHANGELOG.md`, no crash log, foreground never taken.

## Notes
- The project folder moved from `Desktop\My Software\` to `Desktop\My Software - Workspace\`. The `.venv` still works (checked); its `pip.exe` launchers point at the old path, which is harmless because the scripts use `python -m pip`.
- The log records the links you download; check before sending it to someone.
