# How YT Downloader works

## Processes
```
app.py (window)  ──Popen──▶  app.py --probe URL …     one lookup; writes a JSON result file; killed when superseded
                 ──Popen──▶  app.py --job SPEC.json   one download; prints one JSON line per update on stdout
                                 └── ffmpeg, deno       killed with it (taskkill /T) on Cancel or Quit
```
- The same `app.py` (or the frozen exe) is started again with a flag; `engine.child_cmd()` builds the command.
- Only one download runs at a time: a worker thread in the window takes jobs from `jobq` and runs `engine.JobProcess`.
- Helpers write their updates to the real Windows stdout handle (`_event_stream`), because `pythonw.exe` and the windowed exe hide `sys.stdout`.
- Everything the window shows arrives through `App.events` and is applied by `_poll` on the Tk thread every 100 ms. Worker threads never touch widgets.

## A download
1. `_download` builds `Options` (from the version list when the preview is current, otherwise the Quality menu) and queues a `Job`. A lookup still running is cancelled (token + kill).
2. `JobProcess.run` writes the options to a temp JSON file and starts `--job`.
3. In the helper, `run_job` runs yt-dlp with `ignoreerrors=True`:
   - progress is throttled to 5 updates a second; the title is sent only when it changes;
   - every stream file it starts is reported (`file`), so its pieces can be removed later;
   - post-processing steps are reported (`stage`), so a stopped audio conversion can be cleaned up;
   - at the end, captured errors decide the result: Error for a single video, "N of M videos · K unavailable" for playlists, "Already in folder" when yt-dlp found the file already there, "subtitles unavailable" when only subtitles failed.
4. Cancel: queued jobs are just marked; the running one is stopped by `JobProcess.stop()` (kills the tree), then `cleanup_partials` removes `.part`, `.ytdl`, `.part-Frag*`, `.temp.*`, single-stream `.fNNN.ext` files and, for a stopped audio conversion, the half-written audio file and its source.
5. Quit with downloads running asks first (`ConfirmDialog`), then stops and cleans the running job the same way.

## File names
`Title - 1080p [videoID].ext` for video, `Title [videoID].ext` for audio, inside `Playlist title/007 - …` for playlists (folder name max 80 bytes). The ID and height stop two downloads from sharing a name. The playlist folder must be its own path part: a `/` produced inside a field is turned into a look-alike `⧸`.

## Version picks
`analyze_formats` groups YouTube's streams by height / fps / codec family / HDR. A pick downloads `vid+aid` exactly; if those streams have gone (e.g. a retry next day) the fallback is sorted to the same height and, for H.264, the same codec.

## Settings
`settings.json` next to the app, written to a temp file and swapped in (`os.replace`). It has `"version": 1`; every value is checked against the menus when loaded, so damaged or older files fall back to defaults.

## Updating
- `run.bat`: once a day, `pip install -U "yt-dlp[default]" deno` (10 s timeout, 1 retry); the day is marked done only if it worked. The window libraries are pinned in `requirements.txt`.
- "Update downloader engine" button: same packages, refused while downloads run. Helpers start fresh, so new lookups and downloads use the new version without a restart.
- `build_exe.bat` updates the engine before bundling and checks the copied `deno.exe` starts.

## Tests
- `tests/check_engine.py`: names, options, error wording, `run_job` results with a stand-in yt-dlp, clean-up rules, and the helper process against a local web server (normal download, Cancel during download, Cancel during conversion, run under `pythonw`). `--live` downloads a 19-second public clip from YouTube at two qualities.
- `tests/visual.py`: runs the real window on a hidden Windows desktop (`CreateDesktop`), drives it into each screen with fictional sample data, captures with `PrintWindow`, and fails if a window of ours ever becomes the foreground window.
