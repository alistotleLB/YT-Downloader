<p align="center">
  <img src="docs/images/icon.png" width="96" height="96" alt="YT Downloader icon">
</p>

<h1 align="center">YT Downloader</h1>

<p align="center">
  Paste a YouTube or TikTok link, pick the quality you want, and save the video or just its sound to your PC.<br>
  Free, for Windows.
</p>

<p align="center">
  <a href="https://github.com/alistotleLB/YT-Downloader/releases/latest/download/YT-Downloader-Setup.exe"><img src="https://img.shields.io/badge/Download%20for%20Windows-5B8CFF?style=for-the-badge&logo=windows&logoColor=white" alt="Download YT Downloader for Windows" height="44"></a>
</p>

<p align="center">
  <a href="https://github.com/alistotleLB/YT-Downloader/releases/latest"><img src="https://img.shields.io/github/v/release/alistotleLB/YT-Downloader?label=version" alt="Latest version"></a>
  <img src="https://img.shields.io/badge/Windows-10%20%7C%2011-0E1016" alt="Windows 10 and 11">
  <a href="LICENSE"><img src="https://img.shields.io/github/license/alistotleLB/YT-Downloader" alt="MIT license"></a>
</p>

## Download and start

1. Click **Download for Windows** above. You get one file, `YT-Downloader-Setup.exe`.
2. Open it (in your browser's downloads, or your **Downloads** folder).
3. If Windows says "Windows protected your PC", click **More info**, then **Run anyway**. This appears because the app is new and not signed.
4. Click **Install**, then **Finish**. YT Downloader opens, and you'll find it in the Start menu and on your desktop from now on.

No administrator password is needed. The app opens with a short tour that points at the four things you need.

Prefer nothing installed? Get [`YT-Downloader-Windows.zip`](https://github.com/alistotleLB/YT-Downloader/releases/latest/download/YT-Downloader-Windows.zip) instead, extract it and double-click **YT Downloader.exe**. That portable copy doesn't update itself.

![YT Downloader with a video looked up, two downloads in progress, one queued and two finished](docs/images/main-window.png)

## Your first download

1. Copy a link from YouTube or TikTok (for example from the address bar or the **Share** button).
2. Click into YT Downloader. The link is pasted for you and the video's title and picture appear.
3. Pick a **Resolution** and **Format**. Both menus list what this video really has; the line under the picture shows the estimated size.
4. Click **Add to queue**. The download appears on the right with its progress, speed and time left. The video stays on the left, so you can add another version or another part of it. To go on to the next video, just copy its link. When it says **Finished**, click the folder button to open it.

Files go to **Downloads\YT Downloader** unless you choose another folder under **Destination**.

## What you can do with it

- **Get the best picture:** the **Resolution** menu goes up to the highest the video offers, up to 4K or 8K. To get the highest every time, open **Settings** (the gear) and tick **Always pick the highest quality**.
- **Download only a part:** click **Part of it** and drag the two yellow ends on the timeline to the bit you want, or type the times. Add more parts and they are joined into one file.
- **Download from TikTok:** paste the link to a TikTok video, just like a YouTube one. Links to a whole profile, hashtag or sound, and photo posts, show a short note instead.
- **Get a file that edits easily:** choose **MP4 · H.264** under **Format**. It opens cleanly in Premiere, Resolve or Final Cut (YouTube offers H.264 up to 1080p).
- **Save only the sound:** switch to **Audio** and choose MP3, M4A or WAV and the bitrate.
- **Tidy file names:** files are named like `My video - 1080p.mp4`. Tick **Put the publish date in file names** in **Settings** to get `2026-12-03 - My video - 1080p.mp4`, so your folder sorts by date. A new file never replaces an old one: it becomes `My video - 1080p (2).mp4`.
- **Name the file yourself:** change the **Title** before you add the video.
- **One video at a time:** downloading whole playlists is switched off for now. A playlist link shows a short note; a video link that is part of a playlist or Mix downloads just that video.
- **Add subtitles:** under **Subtitles**, tick the languages you want (English, Arabic, French and more). They're saved as `.srt` files next to the video.
- **Queue as many as you like:** two downloads run at once and the others wait their turn. The tabs show what's active, queued and finished. **Pause** stops one and keeps what it has so far; resume it later and it carries on. **Cancel** (in the **⋯** menu) stops one straight away and removes its unfinished files. Closing the app keeps the list: running downloads are paused and waiting ones carry on next time.
- **Open members-only or age-restricted videos:** open **Settings** (the gear), then **Sign in through your browser**, and pick the browser where you're signed in to YouTube or TikTok.

## Staying up to date

YouTube and TikTok change often, and the download engine inside the app (yt-dlp) has to keep up. The bottom of the window always shows its status: a green dot means up to date, amber means an update is out.

Click it, or **About and updates** in **Settings** (the gear), to see the installed and newest versions and what changed. When a new version of YT Downloader itself is published, the app downloads it in the background. About then shows what's new in it and a **Restart to update** button: the app closes, updates and opens again by itself. After you update, the app shows you once what's new.

| First-run tour | About |
| --- | --- |
| ![Tour step 2 of 4, with the Resolution menu ringed in amber](docs/images/tour.png) | ![About window showing the version, engine status and what's new](docs/images/about.png) |

## Requirements

- Windows 10 or 11, 64-bit
- About 250 MB of free space for the app, plus room for your videos
- An internet connection

## Questions

**Is it allowed to download from YouTube or TikTok?**
Only download videos you made, that are licensed for reuse, or that you otherwise have permission to save. Downloading can be against YouTube's and TikTok's terms.

**The Version list only goes up to 360p.**
An orange message under the preview explains why. Open **Settings** (the gear), then **Versions and engine check**: it tests the parts the app needs. If something is missing, download the installer again and run it.

**Downloads stopped working after a while.**
YouTube or TikTok probably changed something. Open **About**: if a newer YT Downloader is out, click **Restart to update**. The app carries its own engine, so a new version is how it catches up.

**How do I remove it?**
Open **Settings**, then **Apps**, then **Installed apps**, find YT Downloader and choose **Uninstall**. Your downloaded videos stay where they are.

**A video says it's members-only or asks you to sign in.**
Open **Settings** (the gear), pick your browser under **Sign in through your browser** and try again. Firefox works most reliably; close Chrome first if you use it.

**Something went wrong. What do I send?**
The file `YT Downloader.log` records every lookup and download. In the installed app it's in `%APPDATA%\YT Downloader` (paste that into the File Explorer address bar); in the portable copy it's next to the exe. It contains the links you used, so check it before sending it to anyone.

## Known limitations

- Windows only.
- The app isn't signed, so Windows warns you the first time you open the installer (see step 3 above).
- In the downloaded app, **Update engine** is switched off: new versions of YT Downloader bring the newest engine. People who run the app from its source files (see below) can update the engine from About.

## For developers

You can also run YT Downloader from its source with `run.bat`, which keeps the engine updated daily. How it's built and tested is in [docs/DEVELOPING.md](docs/DEVELOPING.md).

## License and credits

Created by Ali Chehade Farhat. Released under the [MIT License](LICENSE).

Built on [yt-dlp](https://github.com/yt-dlp/yt-dlp), [FFmpeg](https://ffmpeg.org), [Deno](https://deno.com) and [CustomTkinter](https://github.com/TomSchimansky/CustomTkinter).
