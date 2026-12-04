<p align="center">
  <img src="docs/images/icon.png" width="96" height="96" alt="YT Downloader icon">
</p>

<h1 align="center">YT Downloader</h1>

<p align="center">
  Paste a YouTube link, pick the quality you want, and save the video or just its sound to your PC.<br>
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

![YT Downloader with a video looked up, one download in progress and two finished](docs/images/main-window.png)

## Your first download

1. Copy a link from YouTube (for example from the address bar or the **Share** button).
2. Click into YT Downloader. The link is pasted for you and the video's title and picture appear.
3. Open the **Version** menu. It lists the qualities this video really has, with an estimated size, such as "2160p · VP9 · ~1.4 GB".
4. Click **Download**. The row at the bottom shows progress. When it says **Done**, click **Show file** to open the folder.

Files go to **Downloads\YT Downloader** unless you choose another folder with **Browse…**.

## What you can do with it

- **Get the best picture:** "★ Best quality" picks the highest resolution YouTube offers, up to 4K or 8K.
- **Get a file that edits easily:** "✎ Best for editing" saves an H.264 MP4 that opens cleanly in Premiere, Resolve or Final Cut (YouTube offers H.264 up to 1080p).
- **Save only the sound:** switch to **Audio** and choose MP3, M4A or WAV and the bitrate.
- **Save a whole playlist:** tick **Whole playlist** and each video lands, numbered, in its own folder. Private or deleted videos are skipped and the row tells you how many ("48 of 50 videos").
- **Add subtitles:** tick **Subtitles** to save English and Arabic subtitles as `.srt` files next to the video.
- **Queue as many as you like:** paste the next link while one downloads; they wait their turn. **Cancel** stops one straight away and removes its unfinished files.
- **Open members-only or age-restricted videos:** under **Sign-in from**, pick the browser where you're signed in to YouTube.

## Staying up to date

YouTube changes often, and the download engine inside the app (yt-dlp) has to keep up. The bottom of the window always shows its status: a green dot means up to date, amber means an update is out.

Click it, or **About**, to see the installed and newest versions and what changed. When a new version of YT Downloader itself is published, the app downloads it in the background. About then shows what's new in it and a **Restart to update** button: the app closes, updates and opens again by itself. After you update, the app shows you once what's new.

| First-run tour | About |
| --- | --- |
| ![Tour step 2 of 4, with the Version menu ringed in blue](docs/images/tour.png) | ![About window showing the version, engine status and what's new](docs/images/about.png) |

## Requirements

- Windows 10 or 11, 64-bit
- About 250 MB of free space for the app, plus room for your videos
- An internet connection

## Questions

**Is it allowed to download from YouTube?**
Only download videos you made, that are licensed for reuse, or that you otherwise have permission to save. Downloading can be against YouTube's terms.

**The Version list only goes up to 360p.**
A yellow message under the preview explains why. Click **Engine check** at the bottom: it tests the parts the app needs. If something is missing, download the installer again and run it.

**Downloads stopped working after a while.**
YouTube probably changed something. Open **About**: if a newer YT Downloader is out, click **Restart to update**. The app carries its own engine, so a new version is how it catches up.

**How do I remove it?**
Open **Settings**, then **Apps**, then **Installed apps**, find YT Downloader and choose **Uninstall**. Your downloaded videos stay where they are.

**A video says it's members-only or asks you to sign in.**
Pick your browser under **Sign-in from** and try again. Firefox works most reliably; close Chrome first if you use it.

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
