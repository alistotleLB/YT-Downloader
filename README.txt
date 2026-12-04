YT DOWNLOADER  (portable, Windows 10/11)
========================================
The version you're running is shown at the bottom of the window.

START
  Double-click  run.bat
  - First launch: installs everything into a private .venv folder inside this folder
    (yt-dlp, ffmpeg, a small JavaScript runtime that YouTube needs). About a minute.
    If Python isn't installed, it offers to install it with winget.
  - Later launches: once a day it first checks for a newer yt-dlp, which takes a few
    seconds (YouTube changes often - updating is what keeps downloads working).
    Without internet it skips the check and starts anyway.
  - The first time you open the app, a 4-step tour shows you around (Skip any time).

ENGINE STATUS AND ABOUT
  Bottom right, a coloured dot says whether the download engine (yt-dlp) is up to date:
  green = up to date, amber = an update is out, red = an update failed,
  grey = couldn't check (no internet). Click it, or "About", to see the installed and
  newest versions, check again, update the engine, see what's new, or replay the tour.
  After the app itself is updated, it shows "What's new" once.

USE
  1. Copy a video link and open the app - it fills the box automatically
     (or press Paste / Ctrl+V). The title and thumbnail appear.
  2. The app checks what the video really offers and fills the "Version" list with
     the real options (resolution, fps, codec, approximate size):
       ★ Best quality         = the highest resolution available (often VP9, up to 4K/8K)
       ✎ Best for editing     = H.264 MP4 (plays everywhere, imports cleanly into Resolve/
                                Premiere). YouTube only offers H.264 up to 1080p.
     Pick Audio instead for MP3 / M4A / WAV. "All versions..." shows every stream.
     The queue row shows what was actually downloaded, e.g. "Done · 2160p VP9 · 412 MB".
     Files are named "Title - 1080p [video ID].mp4", so different qualities never overwrite
     each other. If that exact file is already there, the row says "Already in folder".
     If the list only goes up to 360p, a yellow warning explains why - open
     "Engine check" (bottom right) to see if the JavaScript runtime is working.
  3. Click Download (or press Enter). Add as many links as you like - they queue up.
  4. "Show file" on a finished row opens Explorer on the file.
     Cancel stops a download straight away (even while merging or converting) and
     removes its unfinished files. Closing the window while downloads are running
     asks first.

OPTIONS
  Whole playlist     - downloads every video of a playlist into its own sub-folder.
                       Videos that are private or deleted are skipped ("Done · 48 of 50 videos").
  Subtitles          - saves English + Arabic subtitles as .srt next to the video.
  Sign-in from       - for age-restricted / members-only videos, or the "confirm you're
                       not a bot" message: choose the browser where you're signed in
                       to YouTube (Firefox is the most reliable; close Chrome first).

OPTIONAL: the Windows app and its installer
  Run run.bat once, then build_exe.bat (needs NSIS: winget install NSIS.NSIS).
  dist\release\ then holds YT-Downloader-Setup.exe (the installer) and
  YT-Downloader-Windows.zip (portable). run.bat stays the way to run from source.

TROUBLESHOOTING
  Every lookup and download is written to "YT Downloader.log" in this folder.
  If something goes wrong, send that file - it shows exactly what happened.
  A lookup that takes more than 60 s is stopped; press "Retry lookup", or just
  click Download (the Quality menu is used instead of the version list).

FILES
  app.py, engine.py, appinfo.py   source   settings.json   your choices, saved as you go
  CHANGELOG.md         what changed in each version
  Downloads go to      %USERPROFILE%\Downloads\YT Downloader   (change with Browse)

Please only download content you own, that is licensed for reuse, or that you
otherwise have permission to save. Downloading may be against the platform's terms.

VERSION HISTORY
  See CHANGELOG.md.
