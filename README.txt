YT DOWNLOADER  v1.3.1  (portable, Windows 10/11)
================================================

START
  Double-click  run.bat
  - First launch: installs everything into a private .venv folder inside this folder
    (yt-dlp, ffmpeg, a small JavaScript runtime that YouTube needs). About a minute.
    If Python isn't installed, it offers to install it with winget.
  - Later launches: opens instantly, and quietly updates yt-dlp once a day
    (YouTube changes often - updating is what keeps downloads working).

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

OPTIONS
  Whole playlist     - downloads every video of a playlist into its own sub-folder.
                       Videos that are private or deleted are skipped ("Done · 48 of 50 videos").
  Subtitles          - saves English + Arabic subtitles as .srt next to the video.
  Sign-in from       - for age-restricted / members-only videos, or the "confirm you're
                       not a bot" message: choose the browser where you're signed in
                       to YouTube (Firefox is the most reliable; close Chrome first).

OPTIONAL: single EXE
  Run run.bat once, then build_exe.bat -> dist\YT Downloader\YT Downloader.exe
  (keep the folder together). The exe can't self-update; run build_exe.bat again
  to refresh yt-dlp. run.bat is the recommended way to launch.

TROUBLESHOOTING
  Every lookup and download is written to "YT Downloader.log" in this folder.
  If something goes wrong, send that file - it shows exactly what happened.
  A lookup that takes more than 60 s is stopped; press "Retry lookup", or just
  click Download (the Quality menu is used instead of the version list).

FILES
  app.py / engine.py   source        settings.json   created on first close
  Downloads go to      %USERPROFILE%\Downloads\YT Downloader   (change with Browse)

Please only download content you own, that is licensed for reuse, or that you
otherwise have permission to save. Downloading may be against the platform's terms.

VERSION HISTORY
  1.3.1  Fixed: a file with the same name was skipped but shown as "Done"; one missing video
         stopped a whole playlist; playlists now really get their own folder; a subtitle
         that can't be fetched no longer stops the video; clearer error messages.
  1.3.0  Fixed: a second link got stuck on "Looking up video..." (thumbnail bug).
  1.2.0  Lookups run separately with a 60 s timeout + Retry button; log file added.
  1.1.0  "Version" list shows the real qualities a video offers; Engine check window.
  1.0.0  First release: paste a link, video/audio download, queue, playlists, subtitles.
