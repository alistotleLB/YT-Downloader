# YT Downloader: where things stand

**Version 1.6.0** released (2026-12-04). **1.7.0** (the redesign) is on branch `claude/project-thread-rcmw1e`, not released. Public repo github.com/alistotleLB/YT-Downloader.

## Design direction
From 1.7.0, Ali's own mockup (2026-12-05: "I want to uplift the app's UI .. here is what I want you to work on: Remain as faithful to the design as possible." Then "Ok, execute B" = build everything the mockup shows). Dark neutral (#141619 window, #1C1F21 panel, fields #17191B with #3E4144 borders), one amber accent #FFB020 (dark text on it) for actions, selection and progress; orange #FF8F4F means "needs you", green/red finished/failed, always with words. Segoe UI. Lucide line icons (ISC, `assets/icons/`). Layout: "New download" panel on the left (link + Paste, picture with duration, Title, Video/Audio, Resolution/Format, Subtitles, Destination, Add to queue); "Downloads" on the right with All/Active/Queued/Finished tabs and rows (picture, title, format line, progress with speed and time left, one action button, ⋯ menu). The window keeps Windows' own title bar (tinted on Windows 11); the gear sits at the top right of Downloads. Earlier navy/blue direction C (1.5.0) is replaced.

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

## 1.7.0: the mockup redesign (released 2026-12-05)
- New look as above; new amber app icon (same arrow shape); installer pictures recoloured.
- New features from the mockup: tabs with counts, row pictures and durations, Pause/Resume (keeps the `.part` files, continues from them), two downloads at once, editable title (becomes the file name, still with height and ID), subtitle language picker (13 languages, saved as `sub_langs`).
- After Ali's Windows tests (2026-12-05): menus drawn by the app (not Tk/Windows menus) and opened at their button; "Open in YouTube" in ⋯; rows stay on "Starting…" until bytes arrive; paused rows warn "Paused downloads might not resume properly after an hour"; the list is remembered across restarts (`queue.json`, quit pauses running downloads instead of deleting their files).
- Moved: "Sign-in from", "Engine check" (Versions and engine check), "Open folder", About and the tour now sit in the gear menu; "Whole playlist" appears only for playlist links; Download is "Add to queue".
- Checked in the cloud (Linux, not Windows): engine checks 18 pass (the 3 that need Windows can't run there), new `helper_pause_resume` passes, visual.py's 34 screens render with no errors; a two-at-once / pause / resume / cancel run against a local server worked. Not yet run on Ali's PC: `tests\visual.py`, `--exe`, `check_installer.py`, a real YouTube download.
- App froze on start after Ali quit during a playlist download (2026-12-05): rows re-laid themselves out in a loop while the saved list was restored. Fixed (row width cached, no layout call inside `<Configure>`); an unreadable `queue.json` is now moved aside to `queue.json.bad`. Not yet confirmed on Ali's PC.
- Playlist audit (2026-12-05): fixed playlist rows showing the first video's title, `playlist?list=` links saved without a folder, and the same link added twice.
- "let's disable the playlist download feature for now. If someone plastes a link to a playlist, a small warning appears: Downloading playlists is not supported yet." - Ali, 2026-12-05. Done with `PLAYLISTS = False` in `app.py` (the playlist code stays; set True to bring it back). A video link carrying list= or a Mix downloads just that video. A future playlist picker (select, ranges, size warning, grouped rows) was discussed, not built.

- Menus drew slowly on Windows (Ali, 2026-12-05): each menu is now one canvas with a prepared background picture, painted in one go instead of a stack of customtkinter buttons. Not yet confirmed on Ali's PC.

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
- 2026-12-05: `tests\check_installer.py` deleted Ali's real Start menu and desktop shortcuts. His installed copy's Installed apps entry was already missing, so the test's only guard didn't stop it, and the test's installer and uninstaller use the same shortcut names. It now also refuses when the install folder or a shortcut exists. Reinstalling (1.7.0 setup) brings the shortcuts back.
