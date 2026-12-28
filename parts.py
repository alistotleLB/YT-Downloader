"""Downloading only parts of a video: the times, the cutting and joining (ffmpeg), the subtitles, and the small
pictures on the timeline. No window code. A part is [start, end] in seconds; a list of parts is in video order
and never overlaps."""
from __future__ import annotations

import io
import os
import re
import subprocess
import tempfile
import threading
import time
import urllib.request
import uuid
from typing import Callable, Optional

import ahead
import winjob

MIN_PART = 1.0  # seconds: the shortest part
MAX_PARTS = 10
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


# --------------------------------------------------------------------------- #
# Times
# --------------------------------------------------------------------------- #
def fmt_time(sec: float) -> str:
    """'4:12', '1:02:33', and '0:12.4' when it isn't a whole second."""
    tenths = int(round(max(0.0, float(sec)) * 10))
    s, t = divmod(tenths, 10)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return (f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}") + (f".{t}" if t else "")


_TIME_RE = re.compile(r"^(?:(?:(\d{1,3}):)?(\d{1,3}):)?(\d{1,6}(?:[.,]\d+)?)$")


def parse_time(text: str) -> Optional[float]:
    """'4:12', '1:02:33', '4:12.5' or plain seconds ('252') -> seconds. None if it isn't a time."""
    m = _TIME_RE.match((text or "").strip())
    if not m:
        return None
    h, mi, s = int(m.group(1) or 0), int(m.group(2) or 0), float(m.group(3).replace(",", "."))
    if m.group(2) is not None and s >= 60 or m.group(1) is not None and mi >= 60:
        return None
    return h * 3600 + mi * 60 + s


def clean(parts, duration: Optional[float] = None) -> list:
    """A safe list of parts: numbers, in order, inside the video, not overlapping, none too short."""
    out: list = []
    try:
        pairs = sorted((float(a), float(b)) for a, b in parts or [])
    except (TypeError, ValueError):
        return []
    for a, b in pairs:
        if not (a == a and b == b and abs(a) < 1e7 and abs(b) < 1e7):
            continue
        a = max(0.0, a, out[-1][1] if out else 0.0)
        if duration:
            b = min(b, float(duration))
        if b - a >= MIN_PART - 0.05:
            out.append([round(a, 3), round(b, 3)])
    return out[:MAX_PARTS]


def total(parts) -> float:
    return sum(b - a for a, b in parts)


def to_end(end, duration) -> bool:
    """Whether a part goes up to the very end of the video (and not just close to it)."""
    return bool(duration) and end >= round(float(duration), 3) - 0.001


def is_whole(parts, duration) -> bool:
    """One part that is the whole video: an ordinary download does that better (nothing is re-encoded)."""
    return len(parts) == 1 and parts[0][0] < 0.001 and to_end(parts[0][1], duration)


def words(parts) -> str:
    """For a row in the list: '4:12 to 6:37' or '3 parts'."""
    if len(parts) == 1:
        return f"{fmt_time(parts[0][0])} to {fmt_time(parts[0][1])}"
    return f"{len(parts)} parts" if parts else ""


def file_words(parts) -> str:
    """The same for a file name, where ':' isn't allowed: '4m12s to 6m37s' or '3 parts'."""
    def t(sec):
        s = int(sec)
        h, rem = divmod(s, 3600)
        return (f"{h}h{rem // 60:02d}m{rem % 60:02d}s" if h else f"{rem // 60}m{rem % 60:02d}s")
    return f"{t(parts[0][0])} to {t(parts[0][1])}" if len(parts) == 1 else f"{len(parts)} parts"


def tag() -> str:
    """A code of a download's own: no two of them can share an unfinished file."""
    return "p" + uuid.uuid4().hex[:12]


def own_tag(stem: str) -> str:
    """That code in a file name without its ending ("Title [ID p0123456789ab]"), or ""."""
    m = re.search(r" (p[0-9a-f]{12})\]$", stem)
    return m.group(1) if m else ""


# --------------------------------------------------------------------------- #
# Cutting and joining
# --------------------------------------------------------------------------- #
class CutError(Exception):
    pass


def _has(codec) -> bool:
    return bool(codec) and codec != "none"


_SECRET = ahead.SECRET
_RECONNECT = ["-reconnect", "1", "-reconnect_streamed", "1", "-reconnect_on_network_error", "1",
              "-reconnect_delay_max", "10", "-reconnect_max_retries", "5"]
# -http_proxy "": a proxy set on this PC is for the internet, never for this address.
_LOCAL = ["-rw_timeout", "120000000", "-http_proxy", ""]


def input_args(fmt: dict) -> list:
    """ffmpeg options for reading one of the site's streams over the internet. Never a cookie: other programs on
    this PC can read a command line. A stream that needs one is read through relay_args."""
    url = fmt.get("url") or ""
    if not re.match(r"^https?://", url, re.I):
        raise CutError("This version of the video can't be cut. Choose another resolution.")
    args = ["-rw_timeout", "30000000"]
    if "m3u8" not in (fmt.get("protocol") or ""):
        args += _RECONNECT
        # YouTube slows a single long request down to about 2.5x playing speed; asked for in pieces (as
        # yt-dlp does), the same stream arrives many times faster.
        size = (fmt.get("downloader_options") or {}).get("http_chunk_size")
        if size:
            args += ["-request_size", str(int(size))]
    headers = {k: v for k, v in (fmt.get("http_headers") or {}).items() if k.lower() not in _SECRET}
    if headers:
        clean_ = {k: re.sub(r"[\r\n]+", " ", str(v)) for k, v in headers.items()}
        args += ["-headers", "".join(f"{k}: {v}\r\n" for k, v in clean_.items())]
    return args


def relay_args(server: "ahead.Server", fmt: dict, open_url: Callable) -> list:
    """The same for a stream that needs cookies: through our own server, which asks with open_url(url, headers)."""
    again = [] if "m3u8" in (fmt.get("protocol") or "") else _RECONNECT
    return [*_LOCAL, *again, "-i", server.relay(fmt["url"], fmt.get("http_headers"), open_url)]


def cookies(jar, url: str, only: tuple = ()) -> Optional[str]:
    """The cookies this address may see, each with the site it belongs to. `only`: just the cookies with these
    names."""
    return "".join(f"{c.name}={c.value}; path={c.path}; domain={c.domain};\r\n"
                   for c in jar.get_cookies_for_url(url) if not only or c.name in only) or None


def _last_packet(cmd: list, after: float = 0.0, before: float = float("inf")) -> tuple:
    """Runs ffmpeg with one stream, copied. Returns (exit code, seconds at the end of its last picture or bit of
    sound, 0 when none begins between `after` and `before`; error text). ffmpeg's own progress leaves out the last
    pictures: a fifth of a second at 10 pictures a second."""
    end, base = 0.0, 1.0
    with tempfile.TemporaryFile() as err:
        p = subprocess.Popen([*cmd, "-c", "copy", "-f", "framecrc", "-"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE, stderr=err, creationflags=NO_WINDOW)
        try:
            for raw in p.stdout:
                if raw.startswith(b"#tb"):  # "#tb 0: 1/12800"
                    a, _, b = raw.split(b":")[1].partition(b"/")
                    base = int(a) / int(b)
                elif not raw.startswith(b"#"):  # stream, decoding time, showing time, duration, size, checksum
                    f = raw.split(b",")
                    at = int(f[2]) * base
                    if after <= at < before:
                        end = max(end, at + int(f[3]) * base)
            code = p.wait()
        except BaseException:
            p.kill()
            p.wait()
            raise
        err.seek(0)
        return code, end, err.read(4000).decode("utf-8", "replace").strip()


def track_length(ffmpeg: str, path: str, kind: str) -> float:
    """Seconds of picture ("v") or sound ("a") in a file, 0 without any."""
    code, sec, _ = _last_packet([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-i", path, "-map", f"0:{kind}:0"])
    return sec if code == 0 else 0.0


def _goes_on(ffmpeg: str, args: list, kind: str, start: float, end: float) -> bool:
    """Whether the site's stream (`args`: how ffmpeg reads it) has anything between these times. Also True when that
    couldn't be found out."""
    code, sec, err = _last_packet([ffmpeg, "-hide_banner", "-nostdin", "-v", "error", *args[:-2], "-ss", f"{start:.3f}",
                                   "-t", f"{end - start:.3f}", *args[-2:], "-map", f"0:{kind}:0", "-copyinkf",
                                   "-copypriorss", "1"], 0.001, end - start)
    if "matches no streams" in err:  # it was read, and has no picture or no sound at all
        return False
    return bool(code or err or sec)


def file_length(ffmpeg: str, path: str) -> Optional[float]:
    """How long a file is, as the joining sees it."""
    r = subprocess.run([ffmpeg, "-hide_banner", "-nostdin", "-i", path], stdin=subprocess.DEVNULL,
                       capture_output=True, creationflags=NO_WINDOW).stderr.decode("utf-8", "replace")
    m = re.search(r"Duration: (\d+):(\d\d):(\d\d(?:\.\d+)?)", r)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3)) if m else None


def run_ffmpeg(cmd: list, on_time: Optional[Callable[[float], None]] = None) -> tuple:
    """Run ffmpeg, reporting how many seconds are done. Returns (exit code, last seconds, error text)."""
    done = 0.0
    with tempfile.TemporaryFile() as err:
        p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=err,
                             creationflags=NO_WINDOW)
        try:
            for raw in p.stdout:
                k, _, v = raw.decode("ascii", "ignore").strip().partition("=")
                if k == "out_time_us" and v.lstrip("-").isdigit():
                    done = max(done, int(v) / 1e6)
                    if on_time:
                        on_time(done)
            code = p.wait()
        except BaseException:
            p.kill()
            p.wait()
            raise
        err.seek(0, os.SEEK_END)
        err.seek(max(0, err.tell() - 4000))
        return code, done, err.read().decode("utf-8", "replace").strip()


def _why(text: str) -> str:
    low = text.lower()
    if "no space left" in low:
        return "The disk is full."
    if "403" in low or "forbidden" in low:
        return "The site refused the download.  → Try again."
    if any(w in low for w in ("connection", "timed out", "resolve", "i/o error", "tls", "end of file",
                              "network", "5xx", "server returned")):
        return "Network problem — check your connection and try again."
    lines = [x for x in text.splitlines() if x.strip()]
    return f"Cutting the video failed ({lines[-1].strip()[:160]})." if lines else "Cutting the video failed."


def _list_line(name: str) -> str:
    return "file '" + name.replace("'", "'\\''") + "'\n"


def cut(ffmpeg: str, info: dict, parts: list, stem: str, audio: Optional[tuple] = None,
        cookie_for: Callable[[str], Optional[str]] = lambda url: None,
        progress: Callable[..., None] = lambda **k: None, open_url: Optional[Callable] = None) -> str:
    """Fetch only the parts, cut exactly, join them, and return the finished file: stem + '.mp4' (or the
    audio format's ending). `audio` is (format, bitrate) for sound only.

    Each part is re-encoded into its own temporary file (that is what makes the cut exact, and gives all parts
    the same shape), with uncompressed sound so there is no gap or click where two parts meet; then they are
    joined without touching the picture again. Everything on the way is named stem + '.temp.…', the names
    engine.cleanup_partials removes after Cancel. With `open_url(url, headers)`, YouTube's streams are read
    ahead through it, and streams that need the cookies of `cookie_for(url)` come through it too (see ahead.py).
    Every piece and the joined file are measured before the file gets its name."""
    fmts = info.get("requested_formats") or [info]
    vi = next((i for i, f in enumerate(fmts) if _has(f.get("vcodec"))), None)
    ai = next((i for i, f in enumerate(fmts) if _has(f.get("acodec"))), None)
    if len(fmts) == 1:  # the site didn't say what is inside: take what's there
        ai = 0 if ai is None else ai
        vi = 0 if vi is None and fmts[0].get("vcodec") is None else vi
    if audio:
        used, vi = [fmts[ai if ai is not None else 0]], None
        ai = 0
    else:
        if vi is None:
            raise CutError("This video has no picture to cut. Choose Audio.")
        used = fmts
    hdr = vi is not None and (used[vi].get("dynamic_range") or "SDR") != "SDR"
    length = info.get("duration")
    want = total(parts)
    temp, before, shown, t0 = [], 0.0, 0.0, time.monotonic()
    out_ext = "mp4" if not audio else audio[0]
    joined, listing = f"{stem}.temp.{out_ext}", f"{stem}.temp.txt"
    server, inputs = None, [input_args(f) + ["-i", f["url"]] for f in used]
    kinds = ["v"] * (vi is not None) + ["a"] * (ai is not None)
    frame = 1.5 / ((used[vi].get("fps") if vi is not None else None) or 10)
    got_all: list = []  # per piece: the seconds of its picture and sound
    try:
        for n, f in enumerate(used):
            if open_url and (f.get("downloader_options") or {}).get("http_chunk_size"):
                server = server or ahead.Server()
                local = server.add(ahead.Stream(f["url"], f.get("http_headers"), open_url, f.get("tbr") or 0,
                                                ahead.second_address(f["url"])))
                inputs[n] = [*_LOCAL, "-i", local]
            elif cookie_for(f["url"]) or any(k.lower() in _SECRET for k in f.get("http_headers") or {}):
                if not open_url:
                    raise CutError("This version of the video can't be cut. Choose another resolution.")
                server = server or ahead.Server()
                inputs[n] = relay_args(server, f, open_url)
        for n, (a, b) in enumerate(parts, 1):
            piece = f"{stem}.temp.{n}.mov"
            temp.append(piece)
            # Up to the end means the real end: the length the site gives is rounded, often down.
            last = to_end(b, length)
            # A little more is read than needed, and the filters cut it: -t alone is a frame off for times that
            # fall between two frames.
            size = [] if last else ["-t", f"{b - a + 0.5:.3f}"]
            end = "" if last else f"end={b - a:.6f}"
            cmd = [ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-progress", "pipe:1", "-y"]
            for args in inputs:
                cmd += [*args[:-2], "-ss", f"{a:.3f}", *size, *args[-2:]]
            if vi is not None:
                # These encoders need an even width and height: an odd one loses its last line.
                cmd += ["-map", f"{vi}:v:0", "-vf", (f"trim={end}," if end else "") +
                        "setpts=PTS-STARTPTS,crop=trunc(iw/2)*2:trunc(ih/2)*2"]
                if hdr:  # keep the 10-bit colours; H.264 players can't show them
                    cmd += ["-c:v", "libx265", "-preset", "fast", "-crf", "18", "-pix_fmt", "yuv420p10le",
                            "-tag:v", "hvc1", "-x265-params", "log-level=error"]
                else:
                    cmd += ["-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p"]
            if ai is not None:
                cmd += ["-map", f"{ai}:a:0?", "-c:a", "pcm_s16le"] + (["-af", f"atrim={end}"] if end else [])
            cmd += ["-map_metadata", "-1", "-map_chapters", "-1", piece]

            def tick(sec, n=n, before=before, size=b - a):
                nonlocal shown
                done = shown = max(shown, before + min(sec, size))  # a second try doesn't take the bar back
                spent = time.monotonic() - t0
                left = (want - done) * spent / done if done > 0.5 and spent > 1 else None
                progress(done=done / want, part=n, eta=left)
            tick(0.0)
            tries = 0
            while True:
                tries += 1
                if server:
                    server.broken()
                code, _, err = run_ffmpeg(cmd, tick)
                broken = server.broken() if server else 0
                if broken:  # ffmpeg only knows that it ended too early
                    err = f"Server returned {broken}"
                if code != 0 or not os.path.isfile(piece):
                    raise CutError(_why(err))
                got = {k: track_length(ffmpeg, piece, k) for k in kinds}
                if got.get("a") == 0 and vi is not None and used[ai].get("acodec") is None:
                    kinds.remove("a")  # the site didn't say whether there is any sound: there is none
                if vi is not None and got["v"] < 0.01 and (err or not got.get("a")):
                    raise CutError(_why(err) if err else "There is no picture in the part you chose. Choose it again.")
                # ffmpeg can end "well" after a lost connection, with a part that is too short, or with only its
                # picture or only its sound too short. Everything has to be there, to about a frame. Only the very
                # end of a video may be a little earlier than the length the site gives.
                near_end = not length or b >= length - 2

                def least(kind, allowed, size=b - a, near_end=near_end):
                    exact = max(0.1, frame if kind == "v" else 0.0)
                    return max(size / 2, size - allowed) if near_end else size - exact
                if max(got.values()) < least(kinds[0], 2.5 if length else 1.0):
                    raise CutError(_why(err) if err else "Network problem — check your connection and try again.")
                short = [k for k in kinds if got[k] < least(k, 1.25)]
                if not short:
                    break
                if err:
                    raise CutError(_why(err))
                # The picture or the sound alone is short and ffmpeg has no complaint. Many videos are like that (the
                # sound really ends before the picture). So the site is asked for what is missing: only when there
                # is nothing there, that is how the video is.
                lost = [k for k in short if _goes_on(ffmpeg, inputs[vi if k == "v" else ai], k, a + got[k] + (
                    frame if k == "v" else 0.1), b)]
                if not lost and not (server and server.broken()):
                    if vi is not None and got["v"] < (b - a) / 2:
                        raise CutError("There is no picture in the part you chose. Choose it again.")
                    break
                if tries == 3:
                    raise CutError("Network problem — check your connection and try again.")
            got_all.append(got)
            before += b - a

        # Whole frames make a piece up to one frame longer or shorter than asked; subtitles follow the real lengths.
        progress(joining=True, lengths=[file_length(ffmpeg, p) or b - a for p, (a, b) in zip(temp, parts)])
        with open(listing, "w", encoding="utf-8", newline="\n") as f:
            f.write("ffconcat version 1.0\n" + "".join(_list_line(os.path.basename(p)) for p in temp))
        cmd = [ffmpeg, "-hide_banner", "-nostdin", "-v", "error", "-progress", "pipe:1", "-y",
               "-f", "concat", "-safe", "0", "-i", listing, "-map_metadata", "-1"]
        if ai is not None:
            # Silence where a part's own sound ends early; keeps sound and picture within 0.02 s after every join.
            cmd += ["-af", "aresample=async=1:min_hard_comp=0.02:first_pts=0"]
        if vi is not None:
            cmd += ["-map", "0:v:0", "-map", "0:a:0?", "-c:v", "copy"]
            if hdr:
                cmd += ["-tag:v", "hvc1"]
            many = max((f.get("audio_channels") or 2) for f in used) > 2
            cmd += ["-c:a", "aac", "-b:a", "384k" if many else "192k", "-movflags", "+faststart"]
        else:
            codec = {"mp3": "libmp3lame", "m4a": "aac", "wav": "pcm_s16le"}[audio[0]]
            cmd += ["-map", "0:a:0", "-c:a", codec]
            if audio[0] != "wav":
                cmd += ["-b:a", f"{audio[1]}k"]
        day = str(info.get("upload_date") or "")
        for key, value in (("title", info.get("title")), ("artist", info.get("uploader") or info.get("channel")),
                           ("date", day), ("comment", info.get("webpage_url"))):
            if value:
                cmd += ["-metadata", f"{key}={value}"]
        code, _, err = run_ffmpeg(cmd + [joined])
        if code != 0 or not os.path.isfile(joined):
            raise CutError(_why(err))
        for kind in kinds:  # each join may shift things by a frame, not more
            slack = 0.1 + len(parts) * (frame if kind == "v" else 0.05)
            if track_length(ffmpeg, joined, kind) < sum(g.get(kind, 0) for g in got_all) - slack:
                raise CutError(_why(err) if err else "The parts couldn't be joined completely. Try again.")
        final = f"{stem}.{out_ext}"
        os.replace(joined, final)
        return final
    finally:
        if server:
            server.close()
        for p in temp + [listing, joined]:
            try:
                os.remove(p)
            except OSError:
                pass


# --------------------------------------------------------------------------- #
# Subtitles
# --------------------------------------------------------------------------- #
_SRT_TIME = re.compile(r"(\d+):(\d\d):(\d\d)[,.](\d{1,3})\s*-->\s*(\d+):(\d\d):(\d\d)[,.](\d{1,3})")


def cut_srt(text: str, parts: list, lengths: Optional[list] = None) -> str:
    """The subtitles of the parts only, moved to where each part is in the new video. `lengths`: how long the pieces
    really are; nothing is shown beyond the end of its piece."""
    cues = []
    for block in re.split(r"\r?\n[ \t]*\r?\n", text.lstrip("\ufeff")):
        lines = block.strip("\r\n").splitlines()
        for i, line in enumerate(lines):
            m = _SRT_TIME.search(line)
            if m:
                g = m.groups()
                a, b = (int(g[k]) * 3600 + int(g[k + 1]) * 60 + int(g[k + 2]) + int(g[k + 3].ljust(3, "0")) / 1000
                        for k in (0, 4))
                cues.append((a, b, "\n".join(lines[i + 1:])))
                break

    def stamp(sec):
        ms = int(round(sec * 1000))
        return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"

    out, offset = [], 0.0
    for (start, end), size in zip(parts, lengths or [b - a for a, b in parts]):
        for a, b, words_ in cues:
            x, y = max(a, start), min(b, end, start + size)
            if y - x > 0.05 and words_.strip():
                out.append(f"{len(out) + 1}\n{stamp(x - start + offset)} --> {stamp(y - start + offset)}\n{words_}\n")
        offset += size
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# Pictures for the timeline
# --------------------------------------------------------------------------- #
def storyboards(info: dict) -> Optional[dict]:
    """YouTube's own small preview pictures: many frames on a few sheets. "strip" is sharp enough for the
    timeline, "large" the best there is (for the picture above it)."""
    levels = []
    for f in info.get("formats") or []:
        fr = f.get("fragments") or []
        w, h, cols, rows, fps = (f.get(k) for k in ("width", "height", "columns", "rows", "fps"))
        if f.get("ext") != "mhtml" or not (w and h and cols and rows and fps):
            continue
        urls = [x.get("url") for x in fr]
        if urls and all(re.match(r"^https?://", u or "", re.I) for u in urls):
            levels.append({"urls": urls, "w": int(w), "h": int(h), "cols": int(cols), "rows": int(rows),
                           "fps": float(fps)})
    if not levels:
        return None
    levels.sort(key=lambda x: x["w"] * x["h"])
    strip = next((x for x in levels if min(x["w"], x["h"]) >= 80), levels[-1])
    return {"strip": strip, "large": levels[-1]}


STILLS_MAX = 10_000_000  # bytes: a video without ready-made pictures is only read for them when it is small
STILLS = 48


def small_stream(info: dict, cookie_for: Callable[[str], Optional[str]]) -> Optional[dict]:
    """For a video without storyboards (TikTok): its smallest stream, if that is small enough to read whole."""
    dur = info.get("duration")
    best = None
    for f in info.get("formats") or []:
        note = ((f.get("format_note") or "") + " " + (f.get("format") or "")).lower()
        if not _has(f.get("vcodec")) or "watermark" in note or "unplayable" in note or f.get("has_drm") \
                or "bytevc2" in f["vcodec"].lower() or not re.match(r"^https?://", f.get("url") or "", re.I) \
                or "m3u8" in (f.get("protocol") or ""):
            continue
        size = f.get("filesize") or f.get("filesize_approx") or (
            f["tbr"] * 125 * dur if f.get("tbr") and dur else None)
        if size and size <= STILLS_MAX and (best is None or size < best[0]):
            best = (size, f)
    if not best or not dur:
        return None
    f = best[1]
    return {"url": f["url"], "http_headers": f.get("http_headers") or {}, "cookie": cookie_for(f["url"]),
            "protocol": f.get("protocol"), "downloader_options": f.get("downloader_options"),
            "w": f.get("width"), "h": f.get("height")}


def _open_with_cookie(url: str, headers: dict, cookie: str):
    """`cookie` as cookies() writes it. Not sent on to another address the site names."""
    req = urllib.request.Request(url, headers=headers)
    req.add_unredirected_header("Cookie", "; ".join(x.split(";")[0] for x in cookie.split("\r\n") if x))
    return urllib.request.urlopen(req, timeout=30)


class Frames:
    """The pictures of one video, loaded in the background. at() never waits: it gives the best picture loaded
    so far and asks for a better one; `ready` is called (from another thread) when something new arrived."""

    # How many sheets are kept, the last used ones. A large one is about 2 MB, and a long video has hundreds. The
    # strip shows fewer sheets at once than this; a smaller number would load them over and over.
    KEEP = {"large": 24, "strip": 64}

    def __init__(self, info: dict, fetch: Callable[[str], bytes], ffmpeg: Optional[str],
                 ready: Callable[[], None]) -> None:
        self.boards = info.get("storyboard")
        self.stream = None if self.boards else info.get("small_stream")
        self.duration = float(info.get("duration") or 0)
        self._fetch, self._ffmpeg, self._ready = fetch, ffmpeg, ready
        self._sheets: dict = {}  # (level, number) -> picture, or None when it couldn't be loaded
        self._wanted: list = []
        self._loading: set = set()
        self._lock = threading.Lock()
        self._busy = 0
        self._proc: Optional[subprocess.Popen] = None
        self._closed = False
        self._stills: Optional[list] = None
        if self.stream and ffmpeg and self.duration:
            threading.Thread(target=self._read_stills, daemon=True).start()

    @property
    def reading(self) -> bool:
        """Whether the small stream is still being read."""
        return bool(self.stream and self._ffmpeg and self._stills is None and not self._closed)

    @property
    def possible(self) -> bool:
        """Whether this video can have pictures at all."""
        return bool(self.boards or (self.stream and self._ffmpeg))

    def close(self) -> None:
        self._closed = True
        with self._lock:
            self._wanted.clear()
            proc = self._proc
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass

    def at(self, sec: float, large: bool = False):
        """The picture nearest to `sec` (a PIL image) or None."""
        if self._stills:
            i = int(sec / self.duration * len(self._stills))
            return self._stills[max(0, min(len(self._stills) - 1, i))]
        if not self.boards:
            return None
        if large:
            got = self._tile("large", sec)
            if got is not None:
                return got
        return self._tile("strip", sec, load=not large)

    def _tile(self, level: str, sec: float, load: bool = True):
        b = self.boards[level]
        per = b["cols"] * b["rows"]
        # The site rounds the rate, and the last sheet may not be full.
        i = max(0, int(sec * b["fps"]))
        n = min(i // per, len(b["urls"]) - 1)
        key = (level, n)
        with self._lock:
            if key not in self._sheets:
                if load and not self._closed and key not in self._loading:
                    if key in self._wanted:
                        self._wanted.remove(key)
                    self._wanted.append(key)  # the newest wish is served first
                    if self._busy < 2:
                        self._busy += 1
                        threading.Thread(target=self._load, daemon=True).start()
                return None
            sheet = self._sheets[key] = self._sheets.pop(key)  # the last used one goes to the end
        if sheet is None:
            return None
        rows = max(1, sheet.height // b["h"])
        cell = min(i - n * per, rows * b["cols"] - 1)
        x, y = cell % b["cols"] * b["w"], cell // b["cols"] * b["h"]
        if x + b["w"] > sheet.width or y + b["h"] > sheet.height:
            return None
        return sheet.crop((x, y, x + b["w"], y + b["h"]))

    def _load(self) -> None:
        from PIL import Image
        while True:
            with self._lock:
                if self._closed or not self._wanted:
                    self._busy -= 1
                    return
                key = self._wanted.pop()
                if key in self._sheets or key in self._loading:
                    continue
                self._loading.add(key)
            sheet = None
            for again in (True, False):
                try:
                    sheet = Image.open(io.BytesIO(self._fetch(self.boards[key[0]]["urls"][key[1]])))
                    if sheet.width * sheet.height > 40_000_000:
                        raise ValueError("picture too large")
                    sheet = sheet.convert("RGB")
                    break
                except Exception:  # noqa: BLE001 - pictures are optional; the timeline works without them
                    sheet = None
                    if again and not self._closed:
                        time.sleep(0.5)
            with self._lock:
                self._sheets[key] = sheet
                self._loading.discard(key)
                same = [k for k in self._sheets if k[0] == key[0]]
                for old in same[:-self.KEEP[key[0]]]:
                    del self._sheets[old]
            if not self._closed:
                self._ready()

    def _read_stills(self) -> None:
        from PIL import Image
        s, dur, server = self.stream, self.duration, None
        count = max(1, min(STILLS, int(dur * 4)))
        try:
            up = (s.get("h") or 0) > (s.get("w") or 1)
            size = (180, 320) if up else (320, 180)
            box = f"{size[0]}:{size[1]}"
            source = input_args(s) + ["-i", s["url"]]
            if s.get("cookie"):
                server = ahead.Server()
                source = relay_args(server, s, lambda u, h: _open_with_cookie(u, h, s["cookie"]))
            cmd = [self._ffmpeg, "-hide_banner", "-nostdin", "-v", "error", *source[:-2],
                   "-end_offset", str(STILLS_MAX), *source[-2:], "-map", "0:v:0", "-vf",
                   f"fps={count / dur:.6f}:round=down,scale={box}:force_original_aspect_ratio=decrease,"
                   f"pad={box}:(ow-iw)/2:(oh-ih)/2", "-frames:v", str(count), "-f", "rawvideo", "-pix_fmt", "rgb24",
                   "pipe:1"]
            with self._lock:
                if self._closed:
                    return
                self._proc = winjob.start(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                          stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
            data = self._proc.stdout.read()
            self._proc.wait()
            one = size[0] * size[1] * 3
            got = [Image.frombytes("RGB", size, data[i:i + one]) for i in range(0, len(data) - one + 1, one)]
            if len(got) < count * 0.5:
                raise ValueError(f"only {len(got)} of {count} pictures")
            got += [got[-1]] * (count - len(got))
            self._stills = got
        except Exception:  # noqa: BLE001 - optional, as above
            self.stream = None
        finally:
            if server:
                server.close()
        if not self._closed:
            self._ready()
