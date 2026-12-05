"""Download engine: a thin, GUI-free wrapper around yt-dlp."""
from __future__ import annotations

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass, field
from typing import Callable, Optional

import yt_dlp
from yt_dlp.utils import DownloadCancelled, DownloadError

# --------------------------------------------------------------------------- #
# Paths / external tools
# --------------------------------------------------------------------------- #


def app_dir() -> str:
    if getattr(sys, "frozen", False):
        return os.path.dirname(sys.executable)
    return os.path.dirname(os.path.abspath(__file__))


def find_ffmpeg() -> Optional[str]:
    """ffmpeg ships inside the imageio-ffmpeg wheel, so no manual install is needed."""
    try:
        import imageio_ffmpeg

        p = imageio_ffmpeg.get_ffmpeg_exe()
        if p and os.path.isfile(p):
            return p
    except Exception:
        pass
    return shutil.which("ffmpeg")


def find_deno() -> Optional[str]:
    """YouTube needs a JavaScript runtime for signature solving; the `deno` wheel provides one."""
    for name in ("deno.exe", "deno"):
        p = os.path.join(app_dir(), name)
        if os.path.isfile(p):
            return p
    try:
        from deno import find_deno_bin

        p = find_deno_bin()
        if p and os.path.isfile(p):
            return p
    except Exception:
        pass
    return shutil.which("deno")


# --------------------------------------------------------------------------- #
# Choices shown in the UI
# --------------------------------------------------------------------------- #

QUALITIES = {
    "Best available": None,
    "2160p (4K)": 2160,
    "1440p": 1440,
    "1080p": 1080,
    "720p": 720,
    "480p": 480,
    "360p": 360,
}
CODECS = {
    "MP4 · H.264 (best for editing)": "h264",
    "Highest quality · VP9/AV1": "best",
}
AUDIO_FORMATS = ["mp3", "m4a", "wav"]
AUDIO_BITRATES = ["320", "256", "192", "128"]
COOKIE_BROWSERS = ["None", "firefox", "edge", "chrome", "brave"]
# Subtitle languages offered in the picker: yt-dlp code -> name shown.
SUB_LANGS = {
    "en": "English", "ar": "Arabic", "fr": "French", "es": "Spanish", "de": "German", "it": "Italian",
    "pt": "Portuguese", "tr": "Turkish", "ru": "Russian", "hi": "Hindi", "ja": "Japanese", "ko": "Korean",
    "zh-Hans": "Chinese",
}

# --------------------------------------------------------------------------- #
# URL helpers
# --------------------------------------------------------------------------- #

_HTTP_RE = re.compile(r"https?://[^\s<>\"']+", re.I)
_BARE_YT_RE = re.compile(
    r"(?:[\w-]+\.)*(?:youtube\.com|youtu\.be|youtube-nocookie\.com)/[^\s<>\"']+", re.I
)
_YT_HOST_RE = re.compile(r"^https?://(?:[\w-]+\.)*(?:youtube\.com|youtu\.be|youtube-nocookie\.com)/", re.I)


def extract_url(text: str) -> Optional[str]:
    """Pull the first link out of arbitrary pasted text."""
    if not text:
        return None
    m = _HTTP_RE.search(text)
    if m:
        return m.group(0).rstrip(".,;)")
    m = _BARE_YT_RE.search(text)
    if m:
        return "https://" + m.group(0).rstrip(".,;)")
    return None


def is_youtube(url: str) -> bool:
    return bool(_YT_HOST_RE.match(url or ""))


def is_playlist_link(url: str) -> bool:
    """A link to a whole playlist (youtube.com/playlist?list=…), not to one video that happens to carry
    a list= or Mix parameter (watch?v=…&list=…, youtu.be/ID?list=…)."""
    if not is_youtube(url):
        return False
    u = urllib.parse.urlsplit(url if "://" in url else "https://" + url)
    q = urllib.parse.parse_qs(u.query)
    if not q.get("list") or q.get("v"):
        return False
    path = u.path.rstrip("/").lower()
    return path in ("/playlist", "/watch", "")


# --------------------------------------------------------------------------- #
# Options / jobs
# --------------------------------------------------------------------------- #


@dataclass
class Options:
    # When set (from the "available versions" list) the exact streams are downloaded, e.g. "313+251".
    format_id: Optional[str] = None
    merge: Optional[str] = None  # container for the merge: "mp4" or None (let yt-dlp decide)
    # Resolution and codec family of that pick, so a fallback stays close to it if the streams vanish.
    height: Optional[int] = None
    family: Optional[str] = None
    out_dir: str = ""
    mode: str = "video"  # "video" | "audio"
    quality: str = "1080p"  # key of QUALITIES
    codec: str = "MP4 · H.264 (best for editing)"  # key of CODECS
    audio_format: str = "mp3"
    audio_bitrate: str = "320"
    playlist: bool = False
    subtitles: bool = False
    sub_langs: list = field(default_factory=lambda: ["en", "ar"])  # yt-dlp language codes
    cookies: str = "None"
    title: str = ""  # the user's own file name; empty = the video's title. Ignored for playlists.
    resumed: bool = False  # continuing a paused download: finished pieces already on disk are expected


@dataclass
class Job:
    id: int
    url: str
    opts: Options
    title: str = ""
    cancel: "object" = field(default=None, repr=False)  # threading.Event, set by the caller


class CaptureLogger:
    """Collects yt-dlp warnings/errors so the UI can explain problems instead of hiding them."""

    def __init__(self) -> None:
        self.messages: list[str] = []  # warnings and errors, in order
        self.errors: list[str] = []
        self.already: int = 0  # files skipped because they were already in the folder

    def debug(self, msg: str) -> None:
        if "has already been downloaded" in str(msg):
            self.already += 1

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        self.messages.append(_ANSI.sub("", str(msg)))

    def error(self, msg: str) -> None:
        m = _ANSI.sub("", str(msg))
        self.messages.append(m)
        self.errors.append(m)


def base_opts(logger: Optional[CaptureLogger] = None) -> dict:
    o = {
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "retries": 10,
        "fragment_retries": 10,
        "extractor_retries": 3,
        "socket_timeout": 30,
        "windowsfilenames": True,
        "concurrent_fragment_downloads": 4,
        "skip_unavailable_fragments": False,
    }
    # Give yt-dlp every JavaScript runtime we might have; it uses the first one that works.
    runtimes: dict = {}
    deno = find_deno()
    runtimes["deno"] = {"path": deno} if deno else {}
    runtimes["node"] = {}
    o["js_runtimes"] = runtimes
    if logger is not None:
        o["logger"] = logger
    return o


_BAD_NAME = re.compile(r'[\\/:*?"<>|\x00-\x1f]')


def safe_title(text: str, limit: int = 150) -> str:
    """A title the user typed, made safe as a Windows file name: no path or reserved characters,
    no trailing dots or spaces, at most `limit` bytes (like %(title).150B)."""
    t = _BAD_NAME.sub(" ", text or "")
    t = re.sub(r"\s+", " ", t).strip().rstrip(". ")
    b = t.encode("utf-8")[:limit]
    return b.decode("utf-8", "ignore").rstrip(". ")


def output_name(opts: Options) -> str:
    """File name template. The resolution and video ID keep two different downloads from sharing a
    name: otherwise yt-dlp sees the file already there, skips the download and we'd report the old file.
    e.g. "My video - 1080p [VRMmBZUNBWw].mp4", "My video [VRMmBZUNBWw].mp3".
    (yt-dlp can't parse brackets "()" inside the &-replacement, hence the dash.)"""
    custom = safe_title(opts.title) if opts.title and not opts.playlist else ""
    # A literal title: '%' is doubled so yt-dlp doesn't read it as a field.
    name = custom.replace("%", "%%") if custom else "%(title).150B"
    if opts.mode != "audio":
        name += "%(height& - {}p|)s"
    name += " [%(id)s].%(ext)s"
    if opts.playlist:
        # Playlists go into their own sub-folder with numbered files. The folder must be a separate path
        # part: a "/" produced inside a field is cleaned into a look-alike "⧸" and no folder is made.
        # .80B keeps long playlist titles inside Windows' 260-character path limit.
        name = os.path.join("%(playlist_title|).80B", "%(playlist_index&{:0>3} - |)s" + name)
    return name


def build_ydl_opts(opts: Options) -> dict:
    o = base_opts()
    ff = find_ffmpeg()
    if ff:
        o["ffmpeg_location"] = ff

    o["noplaylist"] = not opts.playlist
    # Keep going when one item fails: a deleted playlist video is skipped and a subtitle that can't be
    # fetched becomes a warning. run_job reads the captured errors to decide between Done and Error.
    o["ignoreerrors"] = True
    o["outtmpl"] = os.path.join(opts.out_dir, output_name(opts))

    pps = []
    if opts.mode == "audio":
        o["format"] = "bestaudio/best"
        pp = {"key": "FFmpegExtractAudio", "preferredcodec": opts.audio_format}
        if opts.audio_format != "wav":
            pp["preferredquality"] = opts.audio_bitrate
        pps.append(pp)
    elif opts.format_id:
        # Exact streams picked from the "available versions" list. If they vanish (e.g. a retry the next
        # day), fall back to the nearest match: same codec family when it's H.264, at or below that height.
        o["format"] = f"{opts.format_id}/bv*+ba/b"
        sort = []
        if opts.family == "H.264":
            sort.append("vcodec:h264")
        if opts.height:
            sort.append(f"res:{opts.height}")
        if opts.family == "H.264":
            sort.append("acodec:aac")
        if sort:
            o["format_sort"] = sort
        if opts.merge:
            o["merge_output_format"] = opts.merge
    else:
        cap = QUALITIES.get(opts.quality)
        kind = CODECS.get(opts.codec, "h264")
        o["format"] = "bv*+ba/b"
        sort = []
        if kind == "h264":
            sort += ["vcodec:h264"]
        if cap:
            sort += [f"res:{cap}"]
        if kind == "h264":
            sort += ["acodec:aac"]
            o["merge_output_format"] = "mp4"
        if sort:
            o["format_sort"] = sort

    if opts.mode != "audio" and opts.subtitles:
        o["writesubtitles"] = True
        o["writeautomaticsub"] = True
        o["subtitleslangs"] = [x for x in (opts.sub_langs or []) if x in SUB_LANGS] or ["en"]
        pps.append({"key": "FFmpegSubtitlesConvertor", "format": "srt", "when": "before_dl"})

    pps.append({"key": "FFmpegMetadata", "add_chapters": True, "add_metadata": True})
    o["postprocessors"] = pps

    if opts.cookies and opts.cookies != "None":
        o["cookiesfrombrowser"] = (opts.cookies,)
    return o


# --------------------------------------------------------------------------- #
# Info lookup (preview card)
# --------------------------------------------------------------------------- #


def fetch_info(url: str, playlist: bool = False, cookies: str = "None") -> dict:
    log = CaptureLogger()
    o = base_opts(log)
    o.update({"skip_download": True, "noplaylist": not playlist, "extract_flat": "in_playlist"})
    if cookies and cookies != "None":
        o["cookiesfrombrowser"] = (cookies,)
    try:
        with yt_dlp.YoutubeDL(o) as y:
            info = y.extract_info(url, download=False)
    except Exception as e:
        e.captured_log = log.messages  # type: ignore[attr-defined]
        raise

    is_pl = info.get("_type") == "playlist"
    entries = [e for e in (info.get("entries") or []) if e] if is_pl else []
    thumb = info.get("thumbnail")
    if not thumb and info.get("thumbnails"):
        thumb = info["thumbnails"][-1].get("url")
    if not thumb and entries:
        first = entries[0]
        thumb = first.get("thumbnail") or (first.get("thumbnails") or [{}])[-1].get("url")

    analysis = None if is_pl else analyze_formats(info)
    warnings = list(dict.fromkeys(log.messages))
    js_missing = any("javascript runtime" in w.lower() for w in warnings)
    problem = None
    if analysis and analysis["versions"]:
        top = analysis["max_height"]
        if js_missing:
            problem = ("No JavaScript runtime could be started, so YouTube only returned low-quality streams. "
                       "Open Settings → Versions and engine check for the fix.")
        elif top <= 360 and "youtu" in (info.get("webpage_url") or url):
            problem = (f"YouTube only offered up to {top}p for this video. If it should have more, sign in from "
                       "your browser (Settings → Sign in to YouTube from) or update the engine.")
    return {
        "title": info.get("title") or "Untitled",
        "uploader": info.get("uploader") or info.get("channel") or (entries[0].get("uploader") if entries else "") or "",
        "duration": info.get("duration"),
        "thumbnail": thumb,
        "is_playlist": is_pl,
        "count": len(entries) if is_pl else 1,
        "id": info.get("id"),
        "analysis": analysis,
        "problem": problem,
        "warnings": warnings,
        "table": format_table_text(info) if not is_pl else "",
    }


# --------------------------------------------------------------------------- #
# "What versions does this video actually have?"
# --------------------------------------------------------------------------- #

FAMILY_ORDER = ["VP9", "AV1", "H.265", "H.264"]  # preference for the "best quality" pick


def codec_family(vcodec: Optional[str]) -> str:
    v = (vcodec or "").lower()
    if v.startswith("avc"):
        return "H.264"
    if v.startswith(("vp09", "vp9")):
        return "VP9"
    if v.startswith("av01"):
        return "AV1"
    if v.startswith(("hev", "hvc")):
        return "H.265"
    return (v.split(".")[0] or "?").upper()


def _has(codec) -> bool:
    return bool(codec) and codec != "none"


def _fsize(f: dict, duration) -> Optional[float]:
    n = f.get("filesize") or f.get("filesize_approx")
    if not n and f.get("tbr") and duration:
        n = f["tbr"] * 1000 / 8 * duration
    return n


def analyze_formats(info: dict) -> dict:
    """Group the streams YouTube offers into one entry per resolution / codec family."""
    duration = info.get("duration")
    fmts = [f for f in (info.get("formats") or []) if f.get("ext") != "mhtml" and not f.get("has_drm")]

    def usable(f):
        note = (f.get("format_note") or "") + " " + (f.get("format") or "")
        return "premium" not in note.lower()

    video = [f for f in fmts if _has(f.get("vcodec")) and f.get("height") and usable(f)]
    audio = [f for f in fmts if _has(f.get("acodec")) and not _has(f.get("vcodec")) and usable(f)
             and "drc" not in (f.get("format_note") or "").lower()]

    def https_first(f):
        return 0 if "m3u8" in (f.get("protocol") or "") else 1

    def best_audio(prefer_m4a: bool):
        pool = [a for a in audio if (a.get("ext") == "m4a")] if prefer_m4a else []
        pool = pool or audio
        if not pool:
            return None
        return max(pool, key=lambda a: (https_first(a), a.get("abr") or a.get("tbr") or 0))

    best_m4a, best_any = best_audio(True), best_audio(False)

    groups: dict = {}
    for f in video:
        fam = codec_family(f.get("vcodec"))
        hdr = (f.get("dynamic_range") or "SDR")
        hdr = "" if hdr == "SDR" else hdr
        fps = int(round(f.get("fps") or 30))
        key = (f["height"], fps > 30, fam, hdr)
        cur = groups.get(key)
        rank = (https_first(f), f.get("tbr") or 0)
        if cur is None or rank > cur[0]:
            groups[key] = (rank, f)

    versions = []
    for (height, hi_fps, fam, hdr), (_, f) in groups.items():
        progressive = _has(f.get("acodec"))
        a = None if progressive else (best_m4a if fam == "H.264" and best_m4a else best_any)
        vsize = _fsize(f, duration) or 0
        asize = (_fsize(a, duration) or 0) if a else 0
        fps = int(round(f.get("fps") or 30))
        label = f"{height}p{fps if fps > 30 else ''}{' ' + hdr if hdr else ''} · {fam}"
        size = (vsize + asize) or None
        if size:
            label += f" · ~{fmt_size(size)}"
        mp4_ok = fam == "H.264" and (progressive or (a is not None and a.get("ext") == "m4a"))
        versions.append({
            "label": label,
            "vid": f["format_id"],
            "aid": a["format_id"] if a else None,
            "height": height, "fps": fps, "family": fam, "hdr": hdr, "size": size,
            "merge": "mp4" if mp4_ok else None,
        })

    def order(v):
        fam_rank = FAMILY_ORDER.index(v["family"]) if v["family"] in FAMILY_ORDER else 99
        return (-v["height"], -v["fps"], bool(v["hdr"]), fam_rank)

    versions.sort(key=order)
    return {
        "versions": versions,
        "max_height": max((v["height"] for v in versions), default=0),
        "audio_kbps": int(max((a.get("abr") or 0 for a in audio), default=0)),
        "families": sorted({v["family"]: max(x["height"] for x in versions if x["family"] == v["family"])
                            for v in versions}.items(), key=lambda kv: -kv[1]),
    }


def build_version_choices(analysis: dict) -> list[dict]:
    """Dropdown entries: a 'best quality' pick, a 'best for editing' pick, then every real version."""
    vs = analysis["versions"]
    if not vs:
        return []
    out = []
    sdr = [v for v in vs if not v["hdr"]] or vs
    best = sdr[0]
    out.append({**best, "label": f"★ Best quality — {best['label']}"})
    h264 = [v for v in vs if v["family"] == "H.264" and not v["hdr"]]
    if h264:
        e = h264[0]
        out.append({**e, "label": f"✎ Best for editing (MP4) — {e['label']}"})
    out.extend(vs)
    return out


def format_selector(v: dict) -> str:
    return f"{v['vid']}+{v['aid']}" if v.get("aid") else str(v["vid"])


def format_table_text(info: dict) -> str:
    """A readable version of `yt-dlp -F`."""
    duration = info.get("duration")
    rows = []
    for f in info.get("formats") or []:
        if f.get("ext") == "mhtml":
            continue
        kind = "video+audio" if _has(f.get("vcodec")) and _has(f.get("acodec")) else (
            "video" if _has(f.get("vcodec")) else "audio")
        res = ((f"{f['width']}x{f['height']}" if f.get("width") else f"{f['height']}p") if f.get("height") else "audio only")
        rows.append((
            str(f.get("format_id") or ""), str(f.get("ext") or ""), res, str(int(f["fps"])) if f.get("fps") else "",
            str((f.get("vcodec") if _has(f.get("vcodec")) else f.get("acodec")) or ""), kind,
            fmt_size(_fsize(f, duration)) or "?", f"{f['tbr']:.0f}k" if f.get("tbr") else "",
            (f.get("format_note") or "").strip(),
        ))
    head = ("ID", "EXT", "RESOLUTION", "FPS", "CODEC", "TYPE", "SIZE", "RATE", "NOTE")
    rows.sort(key=lambda r: (r[5] == "audio", -(int(r[2].split("x")[-1]) if "x" in r[2] else 0), r[0]))
    widths = [max(len(head[i]), *(len(r[i]) for r in rows)) if rows else len(head[i]) for i in range(len(head))]
    fmt = "  ".join(f"{{:<{w}}}" for w in widths)
    return "\n".join([fmt.format(*head), fmt.format(*("-" * w for w in widths))] + [fmt.format(*r) for r in rows])


def diagnose(app_version: str = "?") -> list[tuple[bool, str]]:
    """Quick health check of the pieces YouTube downloads depend on."""
    out: list[tuple[bool, str]] = [(True, f"YT Downloader {app_version}")]
    out.append((True, f"yt-dlp {yt_dlp.version.__version__}"))
    try:
        from importlib.metadata import version

        out.append((True, f"yt-dlp-ejs {version('yt-dlp-ejs')} (YouTube challenge scripts)"))
    except Exception:
        out.append((False, "yt-dlp-ejs is NOT installed — YouTube will be limited. Run run.bat to reinstall."))
    deno = find_deno()
    if deno:
        try:
            r = subprocess.run([deno, "--version"], capture_output=True, text=True, timeout=15,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            first = (r.stdout or r.stderr or "").strip().splitlines()[0] if r.returncode == 0 else ""
            if first:
                out.append((True, f"JavaScript runtime OK: {first}  ({deno})"))
            else:
                out.append((False, f"deno found but would not start (exit {r.returncode}): {deno}  — "
                                   "antivirus may be blocking it."))
        except Exception as e:  # noqa: BLE001
            out.append((False, f"deno found but failed to run ({e}): {deno}"))
    else:
        node = shutil.which("node")
        out.append((bool(node), f"JavaScript runtime: using Node at {node}" if node else
                    "NO JavaScript runtime found — YouTube returns only low-quality streams. "
                    "Delete the .venv folder and run run.bat again (it installs deno)."))
    ff = find_ffmpeg()
    out.append((bool(ff), f"ffmpeg: {ff}" if ff else "ffmpeg NOT found — merging video+audio will fail."))
    return out


THUMB_MAX_BYTES = 5_000_000


def fetch_thumbnail(url: str, timeout: int = 15) -> bytes:
    """Preview picture: web links only (never a local file) and at most 5 MB."""
    if not re.match(r"^https?://", url or "", re.I):
        raise ValueError("not a web link")
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = r.read(THUMB_MAX_BYTES + 1)
    if len(data) > THUMB_MAX_BYTES:
        raise ValueError("preview picture too large")
    return data


def prepare_thumbnail(data: bytes, size=(192, 108)):
    """Decode and crop to 16:9 off the UI thread (removes letterbox bars). Returns a small PIL image."""
    import io

    from PIL import Image

    im = Image.open(io.BytesIO(data))
    if im.width * im.height > 40_000_000:
        raise ValueError("preview picture too large")
    im = im.convert("RGB")
    w, h = im.size
    target = 16 / 9
    if w / h > target:  # crop sides
        nw = int(h * target)
        im = im.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    else:  # crop top/bottom
        nh = int(w / target)
        im = im.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
    im.thumbnail((size[0] * 2, size[1] * 2))  # 2x for sharp display on high-DPI screens
    return im


# --------------------------------------------------------------------------- #
# Formatting helpers
# --------------------------------------------------------------------------- #


def fmt_duration(sec) -> str:
    if not sec:
        return ""
    sec = int(sec)
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def fmt_speed(bps) -> str:
    if not bps:
        return ""
    for unit in ("B/s", "KB/s", "MB/s", "GB/s"):
        if bps < 1024 or unit == "GB/s":
            return f"{bps:.1f} {unit}" if unit != "B/s" else f"{bps:.0f} {unit}"
        bps /= 1024
    return ""


def fmt_size(n) -> str:
    if not n:
        return ""
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}" if unit != "B" else f"{n:.0f} B"
        n /= 1024
    return ""


_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def friendly_error(exc: BaseException) -> str:
    msg = _ANSI.sub("", str(exc))
    msg = re.sub(r"^ERROR:\s*", "", msg).strip()
    low = msg.lower()
    age = ("age-restricted", "age restricted", "confirm your age", "inappropriate for some users")
    if "sign in to confirm" in low or "not a bot" in low or any(a in low for a in age):
        return msg.split("\n")[0] + "  → Open Settings (the gear), pick your browser under “Sign in to YouTube from” and try again."
    if "requested format is not available" in low:
        return "That quality/codec isn't available for this video.  → Try “Best available” or the other codec."
    if "private video" in low or "members-only" in low or "join this channel" in low:
        return msg.split("\n")[0] + "  → Open Settings (the gear), pick your browser under “Sign in to YouTube from” and try again."
    if "unsupported url" in low:
        return "That doesn't look like a link yt-dlp can download."
    if "urlopen error" in low or "getaddrinfo" in low or "timed out" in low:
        return "Network problem — check your connection and try again."
    return msg.split("\n")[0][:300]


# --------------------------------------------------------------------------- #
# Running a job
# --------------------------------------------------------------------------- #


def describe_streams(fmts) -> str:
    """'2160p60 VP9' for the streams actually being downloaded."""
    for f in fmts or []:
        if _has(f.get("vcodec")) and f.get("height"):
            fps = int(round(f.get("fps") or 30))
            return f"{f['height']}p{fps if fps > 30 else ''} {codec_family(f.get('vcodec'))}"
    for f in fmts or []:
        if _has(f.get("acodec")):
            return f"audio {int(f.get('abr') or 0) or ''}k".strip()
    return ""

Emit = Callable[..., None]
SUB_EXTS = (".vtt", ".srt", ".ass", ".ttml", ".srv1", ".srv2", ".srv3", ".json3", ".lrc")
PROGRESS_EVERY = 0.2  # seconds between progress updates


def run_job(job: Job, emit: Emit) -> None:
    """Blocking. Reports progress through emit(**fields); never raises."""
    cancel = job.cancel
    st = {"pi": None, "name": None, "idx": -1, "last": None, "desc": "", "title": None, "t": 0.0}
    log = CaptureLogger()

    def hook(d: dict) -> None:
        if cancel is not None and cancel.is_set():
            raise DownloadCancelled("Cancelled")
        info = d.get("info_dict") or {}
        fname = d.get("filename") or ""
        if fname.lower().endswith(SUB_EXTS):
            return  # subtitle files would otherwise count as the "video" stream in the progress bar
        # A playlist's row keeps the playlist's name (not each video's) and shows no single video's length.
        in_list = job.opts.playlist and (info.get("playlist_title") or info.get("playlist"))
        name = in_list or info.get("title")
        if name and name != st["title"]:
            st["title"] = name
            emit(title=name, thumb=info.get("thumbnail") or "", duration=0 if in_list else info.get("duration") or 0)
        pi = info.get("playlist_index") or 1
        cnt = info.get("n_entries") or info.get("playlist_count") or 1
        if pi != st["pi"]:
            st.update(pi=pi, name=None, idx=-1)
        n = max(1, len(info.get("requested_formats") or []))
        if not st["desc"] and info.get("requested_formats"):
            st["desc"] = describe_streams(info.get("requested_formats"))

        if d["status"] == "downloading":
            if d.get("filename") != st["name"]:
                st["name"] = d.get("filename")
                st["idx"] += 1
                if fname:
                    emit(file=fname)  # lets Cancel/Quit remove this file's unfinished pieces
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            done = d.get("downloaded_bytes") or 0
            frac = min(1.0, done / total) if total else 0.0
            now = time.monotonic()
            if now - st["t"] < PROGRESS_EVERY and frac < 1.0:
                return  # at most a few redraws a second
            st["t"] = now
            overall = ((pi - 1) + (min(st["idx"], n - 1) + frac) / n) / cnt
            bits = []
            if st["desc"]:
                bits.append(st["desc"])
            if cnt > 1:
                bits.append(f"item {pi}/{cnt}")
            if n > 1:
                bits.append("video" if st["idx"] == 0 else "audio")
            bits.append(f"{frac * 100:.0f}%")
            if d.get("speed"):
                bits.append(fmt_speed(d["speed"]))
            if d.get("eta") is not None:
                bits.append(f"ETA {fmt_duration(d['eta']) or '0:00'}")
            if total:
                bits.append(fmt_size(total))
            emit(status="downloading", progress=overall, detail=" · ".join(bits), speed=fmt_speed(d.get("speed")),
                 eta=d.get("eta"), item=[pi, cnt] if cnt > 1 else None)
        elif d["status"] == "finished":
            fn = d.get("filename") or info.get("filepath")
            if fn:
                st["last"] = fn

    def pp_hook(d: dict) -> None:
        if cancel is not None and cancel.is_set():
            raise DownloadCancelled("Cancelled")
        pp = d.get("postprocessor", "")
        info = d.get("info_dict") or {}
        if d["status"] == "started":
            if st["idx"] < 0:
                return  # steps that run before the download (e.g. preparing subtitles): the row stays on "Starting"
            label = {
                "Merger": "Merging video + audio…",
                "ExtractAudio": "Converting audio…",
                "MoveFiles": "Finishing…",
            }.get(pp, "Processing…")
            emit(status="processing", detail=label, stage=pp)
        elif d["status"] == "finished" and info.get("filepath"):
            st["last"] = info["filepath"]

    try:
        os.makedirs(job.opts.out_dir, exist_ok=True)
        ydl_opts = build_ydl_opts(job.opts)
        ydl_opts["progress_hooks"] = [hook]
        ydl_opts["postprocessor_hooks"] = [pp_hook]
        ydl_opts["logger"] = log
        emit(status="fetching", detail="Reading video info…")
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(job.url, download=True)
        if cancel is not None and cancel.is_set():
            raise DownloadCancelled("Cancelled")
        # ignoreerrors is on, so failures arrive as captured errors instead of exceptions.
        entries = info.get("entries") if info and info.get("_type") == "playlist" else None
        if entries is not None:
            entries = list(entries)
            failed = sum(1 for e in entries if not e)
            if failed == len(entries):
                raise DownloadError(log.errors[0] if log.errors else "None of the playlist's videos could be downloaded.")
        elif not info or log.errors:
            raise DownloadError(log.errors[0] if log.errors else "The download didn't finish.")
        if info and entries is None:
            rd = (info.get("requested_downloads") or [{}])[0]
            path = rd.get("filepath") or info.get("filepath")
            if path:
                st["last"] = path
        if entries is not None:
            parts = ["Done", f"{len(entries) - failed} of {len(entries)} videos"]
            if failed:
                parts.append(f"{failed} unavailable")
            if log.already and not job.opts.resumed:
                parts.append(f"{log.already} already in folder")
        else:
            rd = (info.get("requested_downloads") or [info])[0]
            parts = ["Already in folder" if log.already and not job.opts.resumed else "Done",
                     describe_streams(rd.get("requested_formats") or [rd])]
            try:
                if st["last"] and os.path.isfile(st["last"]):
                    parts.append(fmt_size(os.path.getsize(st["last"])))
            except OSError:
                pass
        if job.opts.subtitles and job.opts.mode != "audio" and any(
                "unable to download video subtitles" in m.lower() for m in log.messages):
            parts.append("subtitles unavailable")
        size = ""
        try:
            if entries is None and st["last"] and os.path.isfile(st["last"]):
                size = fmt_size(os.path.getsize(st["last"]))
        except OSError:
            pass
        emit(status="done", progress=1.0, detail=" · ".join(x for x in parts if x),
             filepath=st["last"] or job.opts.out_dir, size=size, problems=list(log.messages))
    except DownloadCancelled:
        emit(status="cancelled", detail="Cancelled")
    except DownloadError as e:
        if cancel is not None and cancel.is_set():
            emit(status="cancelled", detail="Cancelled")
        else:
            emit(status="error", detail=friendly_error(e), problems=list(log.messages))
    except Exception as e:  # noqa: BLE001 - surface anything to the UI instead of dying silently
        if cancel is not None and cancel.is_set():
            emit(status="cancelled", detail="Cancelled")
        else:
            emit(status="error", detail=friendly_error(e))


def probe_main(argv: list[str]) -> None:
    """Entry point for the lookup child process: app --probe URL PLAYLIST(0/1) COOKIES OUTFILE."""
    import json

    i = argv.index("--probe")
    url, playlist, cookies, out = argv[i + 1], argv[i + 2] == "1", argv[i + 3], argv[i + 4]
    try:
        res = {"ok": True, "info": fetch_info(url, playlist, cookies)}
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "error": friendly_error(e), "log": getattr(e, "captured_log", [])}
    with open(out, "w", encoding="utf-8") as f:
        json.dump(res, f, default=str)


# --------------------------------------------------------------------------- #
# Running a job in its own process (so Cancel and Quit work at any moment)
# --------------------------------------------------------------------------- #

NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
TERMINAL = ("done", "error", "cancelled")


def child_cmd() -> list[str]:
    """How to start this app again as a helper process (lookups and downloads)."""
    if getattr(sys, "frozen", False):
        return [sys.executable]
    return [sys.executable, os.path.join(app_dir(), "app.py")]


def kill_tree(proc: subprocess.Popen) -> None:
    """Stop a helper process and everything it started (ffmpeg, deno)."""
    if proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                           timeout=15, creationflags=NO_WINDOW)
        else:
            proc.kill()
    except Exception:  # noqa: BLE001
        proc.kill()
    try:
        proc.wait(timeout=10)
    except Exception:  # noqa: BLE001
        pass


_STREAM_RE = re.compile(r"\.f[\w-]+\.\w+$")  # "Title [id].f137.mp4": one stream, before merging


def cleanup_partials(files, audio_format: Optional[str] = None, converting: bool = False) -> list[str]:
    """Remove the unfinished pieces a stopped download leaves behind. Only names derived from the files
    this job itself was downloading are touched; finished downloads are never removed."""
    removed: list[str] = []

    def rm(path: str) -> None:
        try:
            if os.path.isfile(path):
                os.remove(path)
                removed.append(path)
        except OSError:
            pass

    for f in dict.fromkeys(files or []):
        e = glob.escape(f)
        for p in [f + ".part", f + ".ytdl", *glob.glob(e + ".part-Frag*")]:
            rm(p)
        stem = _STREAM_RE.sub("", f) if _STREAM_RE.search(f) else os.path.splitext(f)[0]
        if _STREAM_RE.search(f):
            rm(f)  # a single stream waiting to be merged
        for p in glob.glob(glob.escape(stem) + ".temp.*"):
            rm(p)  # merge / metadata output being written
        if audio_format and converting:
            # Converting audio writes straight to the final name, so a stopped conversion looks finished.
            rm(stem + "." + audio_format)
            if not f.lower().endswith("." + audio_format):
                rm(f)  # the downloaded source, only needed for the conversion
    return removed


class JobProcess:
    """One download running in a helper process. run() blocks (call it from a worker thread);
    stop() can be called from any thread, at any moment."""

    def __init__(self, job: Job) -> None:
        self.job = job
        self.proc: Optional[subprocess.Popen] = None
        self.files: list[str] = []
        self.stage: Optional[str] = None
        self.stopped = False
        self.paused = False  # stopped by Pause: keep the unfinished files so Resume can continue them
        self.cleaned = False
        self._lock = threading.Lock()

    def run(self, emit: Emit) -> None:
        fd, spec = tempfile.mkstemp(prefix="ytdl_job_", suffix=".json")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"url": self.job.url, "opts": asdict(self.job.opts)}, f)
        final = None
        try:
            with self._lock:
                if self.stopped or (self.job.cancel is not None and self.job.cancel.is_set()):
                    emit(status="cancelled", detail="Cancelled")
                    return
                self.proc = subprocess.Popen(child_cmd() + ["--job", spec], stdin=subprocess.DEVNULL,
                                             stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                             cwd=app_dir(), creationflags=NO_WINDOW)
            for raw in self.proc.stdout:
                try:
                    k = json.loads(raw)
                except ValueError:
                    continue
                if "file" in k:
                    self.files.append(k.pop("file"))
                if "stage" in k:
                    self.stage = k.pop("stage")
                if k.get("status") in TERMINAL:
                    final = k
                elif k:
                    emit(**k)
            self.proc.wait()
        except Exception as e:  # noqa: BLE001
            final = final or {"status": "error", "detail": f"The download couldn't start ({e})."}
        finally:
            try:
                os.remove(spec)
            except OSError:
                pass
        cancelled = self.job.cancel is not None and self.job.cancel.is_set()
        if final and final.get("status") == "done":
            emit(**final)  # it finished just before Pause or Cancel arrived: the file is complete
        elif self.paused and not cancelled:
            emit(status="paused", detail="Paused")
        elif self.stopped or cancelled:
            self.cleanup()
            emit(status="cancelled", detail="Cancelled")
        elif final:
            emit(**final)
        else:
            code = self.proc.returncode if self.proc else "?"
            emit(status="error", detail=f"The download stopped unexpectedly (code {code}). Press Retry.")

    def stop(self, pause: bool = False) -> None:
        """Stop the download, including a merge or conversion in progress. pause=True keeps its
        unfinished files (yt-dlp continues them when the same job runs again)."""
        with self._lock:
            self.stopped = True
            self.paused = pause
            proc = self.proc
        if proc is not None:
            kill_tree(proc)

    def cleanup(self) -> list[str]:
        if self.cleaned:
            return []
        self.cleaned = True
        o = self.job.opts
        return cleanup_partials(self.files, o.audio_format if o.mode == "audio" else None,
                                converting=self.stage == "ExtractAudio")


def _event_stream():
    """The pipe the parent reads. pythonw.exe and the windowed .exe hide it from sys.stdout (it becomes None
    and app.py swaps in a null file), so on Windows open the real standard-output handle directly."""
    if sys.platform == "win32":
        try:
            import ctypes
            import msvcrt

            get = ctypes.windll.kernel32.GetStdHandle
            get.restype = ctypes.c_void_p
            h = get(-11)  # STD_OUTPUT_HANDLE
            if h and h != ctypes.c_void_p(-1).value:
                return os.fdopen(msvcrt.open_osfhandle(h, os.O_WRONLY), "w", encoding="ascii", newline="\n")
        except Exception:  # noqa: BLE001
            pass
    return sys.stdout


def job_main(argv: list[str]) -> None:
    """Entry point for the download helper process: app --job SPEC.json. Prints one JSON line per update."""
    spec = argv[argv.index("--job") + 1]
    with open(spec, encoding="utf-8") as f:
        data = json.load(f)
    fields = {k for k in Options.__dataclass_fields__}
    opts = Options(**{k: v for k, v in (data.get("opts") or {}).items() if k in fields})
    out = _event_stream()

    def emit(**k) -> None:
        out.write(json.dumps(k, ensure_ascii=True, default=str) + "\n")
        out.flush()

    run_job(Job(0, data["url"], opts), emit)
