"""Download engine: a thin, GUI-free wrapper around yt-dlp."""
from __future__ import annotations

import gc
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

import parts as parts_mod
import winjob
from yt_dlp.networking import Request
from yt_dlp.networking.exceptions import HTTPError
from yt_dlp.postprocessor.common import PostProcessor
from yt_dlp.postprocessor.ffmpeg import FFmpegSubtitlesConvertorPP
from yt_dlp.utils import MEDIA_EXTENSIONS, DownloadCancelled, DownloadError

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
_SITES = r"(?:youtube\.com|youtu\.be|youtube-nocookie\.com|tiktok\.com)"
_BARE_RE = re.compile(_SITES + r"/[^\s<>\"']+", re.I)
_SUBDOMAIN_RE = re.compile(r"(?:[\w-]+\.)+\Z")
_YT_HOST_RE = re.compile(r"^https?://(?:[\w-]+\.)*(?:youtube\.com|youtu\.be|youtube-nocookie\.com)/", re.I)
_TT_HOST_RE = re.compile(r"^https?://(?:[\w-]+\.)*tiktok\.com/", re.I)


def extract_url(text: str) -> Optional[str]:
    """Pull the first link out of arbitrary pasted text."""
    if not text:
        return None
    m = _HTTP_RE.search(text)
    if m:
        return m.group(0).rstrip(".,;)")
    m = _BARE_RE.search(text)
    if m:
        # "www." or "m." is looked for only just before the site's name: from every place in a very long text it
        # took minutes (the clipboard can hold anything).
        before = _SUBDOMAIN_RE.search(text[max(0, m.start() - 100):m.start()])
        return "https://" + (before.group(0) if before else "") + m.group(0).rstrip(".,;)")
    return None


def is_youtube(url: str) -> bool:
    return bool(_YT_HOST_RE.match(url or ""))


def is_tiktok(url: str) -> bool:
    return bool(_TT_HOST_RE.match(url or ""))


def is_supported(url: str) -> bool:
    """A site the app is made for (the clipboard is only picked up for these)."""
    return is_youtube(url) or is_tiktok(url)


def _split(url: str) -> urllib.parse.SplitResult:
    url = (url or "").strip()
    try:
        u = urllib.parse.urlsplit(url if "://" in url else "https://" + url)
        u.hostname  # noqa: B018 - raises for a broken address, as urlsplit itself can
        return u
    except ValueError:
        return urllib.parse.urlsplit("")


def site_name(url: str) -> str:
    """"YouTube", "TikTok", or the address of another site."""
    if is_tiktok(url) or is_youtube(url):
        return "TikTok" if is_tiktok(url) else "YouTube"
    return re.sub(r"^www\.", "", (_split(url).hostname or "").lower()) or "the site"


def _youtube_id(url: str) -> str:
    u = _split(url)
    parts = [x for x in u.path.split("/") if x]
    if (u.hostname or "").lower().endswith("youtu.be"):
        vid = parts[0] if parts else ""
    elif len(parts) >= 2 and parts[0].lower() in ("shorts", "embed", "live", "v", "e"):
        vid = parts[1]
    else:
        vid = (urllib.parse.parse_qs(u.query).get("v") or [""])[0]
    return vid if re.fullmatch(r"[\w-]{11}", vid, re.A) else ""


def same_video(url: str) -> str:
    """One name for all ways to write a link to the same video ("youtube:ID", "tiktok:ID"). A link whose video
    can't be told without going online (vm.tiktok.com/…, other sites) stands for itself."""
    url = (url or "").strip()
    full = url if "://" in url else "https://" + url
    if is_youtube(full) and _youtube_id(full):
        return "youtube:" + _youtube_id(full)
    if is_tiktok(full):
        m = re.search(r"/(?:video|photo|v|embed|embed/v2)/(\d{8,})(?:\.html)?/?$", _split(url).path, re.I)
        if m:
            return "tiktok:" + m.group(1)
    return url


MANY_VIDEOS = "This link shows many videos. Paste the link to one video."
TIKTOK_PHOTO = "TikTok photo posts can't be downloaded. Paste the link to a video."


def tiktok_link_problem(url: str) -> Optional[str]:
    """Why a TikTok link is turned away before the lookup: a profile, hashtag, sound or collection would
    fetch hundreds of videos, and a photo post has no video. None for a video link (or any other site)."""
    if not is_tiktok(url):
        return None
    u = urllib.parse.urlsplit(url)
    host = (u.hostname or "").lower()
    if host.startswith(("vm.", "vt.")):
        return None  # a short share link: always one video
    path = u.path.rstrip("/").lower()
    if "/photo/" in path + "/":
        return TIKTOK_PHOTO
    if "/video/" in path or path.startswith(("/t/", "/embed")):
        return None
    if path.startswith(("/@", "/tag/", "/music/", "/sticker/", "/discover/")):
        return MANY_VIDEOS
    return None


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


# First parts of a YouTube address that aren't a channel's name (youtube.com/NAME is one).
_YT_PAGES = ("watch", "watch_popup", "shorts", "embed", "live", "v", "e", "w", "clip", "attribution_link", "redirect",
             "movie", "shared", "oembed", "post")


def _is_youtube_list(url: str) -> bool:
    """A channel, search, feed or hashtag: looking one up would list everything in it."""
    if not is_youtube(url) or _youtube_id(url):
        return False
    u = _split(url)
    path = [x.lower() for x in u.path.split("/") if x]
    if (u.hostname or "").lower().endswith("youtu.be"):
        return False
    if not path:
        return True  # the front page
    if path[-1] == "live" and len(path) > 1:
        return False  # what a channel sends right now: one video
    if path[0].startswith("@") or path[0] in ("channel", "c", "user", "feed", "results", "hashtag", "playlists",
                                              "gaming", "browse"):
        return True
    return len(path) == 1 and path[0] not in (*_YT_PAGES, "playlist")


def link_problem(url: str, playlists: bool = False) -> Optional[str]:
    """Why a link is turned away before anything is looked up, or None: it stands for many videos or for a TikTok
    photo. `playlists`: a YouTube playlist is fine (a channel or a search never is)."""
    if not playlists and is_playlist_link(url) or _is_youtube_list(url):
        return MANY_VIDEOS
    return tiktok_link_problem(url)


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
    fps: int = 0  # its frames per second and whether it is HDR, to say so when another version had to do; 0 = not known
    hdr: bool = False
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
    date_in_name: bool = False  # start the file name with the day the video was published: "2026-12-03 - "
    parts: list = field(default_factory=list)  # only these [start, end] seconds, joined into one file; empty = whole
    resumed: bool = False  # continuing a paused download: finished pieces already on disk are expected
    # A code of this download's own (new_tag), in every file name while it is being made, so that no two downloads
    # can ever share an unfinished file. Kept across Pause, Resume, Try again and a restart of the app.
    # Empty: a download saved by 1.9.0 or older, whose files have no code.
    tag: str = ""


def new_tag() -> str:
    """The code for Options.tag of a new download."""
    return parts_mod.tag()


@dataclass
class Job:
    id: int
    url: str
    opts: Options
    title: str = ""
    cancel: "object" = field(default=None, repr=False)  # threading.Event, set by the caller
    files: list = field(default_factory=list)  # a resumed download: the unfinished files its paused run left


def job_tag(opts: Options) -> str:
    """The code in this download's file names, or "" (none, or not one of ours in a damaged list)."""
    return opts.tag if isinstance(opts.tag, str) and re.fullmatch(r"p[0-9a-f]{12}", opts.tag) else ""


def wanted_subs(opts: Options) -> list:
    """The subtitle languages to fetch."""
    if not opts.subtitles or opts.mode == "audio":
        return []
    return [x for x in (opts.sub_langs or []) if x in SUB_LANGS] or ["en"]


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
        m = _ANSI.sub("", str(msg)).strip()
        if m:  # yt-dlp also prints empty lines here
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


DATE_FIELD = "%(upload_date>%Y-%m-%d&{} - |)s"  # "2026-12-03 - ", or nothing when the site gives no date


def output_name(opts: Options) -> str:
    """File name template while downloading: "My video - 1080p [VRMmBZUNBWw p0123456789ab].mp4". The code at the
    end is the download's own (Options.tag), so no two downloads share an unfinished file and none finds a file that
    was there before. Once the file is finished, TidyNamePP removes the bracket. A download saved by 1.9.0 or older
    has no code, only the video ID: "My video [VRMmBZUNBWw].mp3".
    (yt-dlp can't parse brackets "()" inside the &-replacement, hence the dash.)"""
    tag = job_tag(opts) or (new_tag() if opts.parts else "")
    limit = 136 if tag else 150  # the code's 14 characters: the longest path stays as long as it was
    custom = safe_title(opts.title, limit) if opts.title and not opts.playlist else ""
    # A literal title: '%' is doubled so yt-dlp doesn't read it as a field.
    name = custom.replace("%", "%%") if custom else f"%(title).{limit}B"
    if opts.date_in_name:
        name = DATE_FIELD + name
    if opts.parts:
        name += f" - {parts_mod.file_words(opts.parts)}"  # "My video - 4m12s to 6m37s - 1080p.mp4"
    if opts.mode != "audio":
        name += "%(height& - {}p|)s"
    name += f" [%(id)s {tag}].%(ext)s" if tag else " [%(id)s].%(ext)s"
    if opts.playlist:
        # Playlists go into their own sub-folder with numbered files. The folder must be a separate path
        # part: a "/" produced inside a field is cleaned into a look-alike "⧸" and no folder is made.
        # .80B keeps long playlist titles inside Windows' 260-character path limit.
        name = os.path.join("%(playlist_title|).80B", "%(playlist_index&{:0>3} - |)s" + name)
    return name


def literal_names(ydl) -> None:
    """The folder and the title are names, not templates. yt-dlp would replace "$HOME", "%TEMP%" or a leading "~" in
    them with this PC's settings; its own way to prevent that ("$$", "%%") fails when other fields come first."""
    ydl._outtmpl_expandpath = lambda template: template


def build_ydl_opts(opts: Options) -> dict:
    o = base_opts()
    ff = find_ffmpeg()
    if ff:
        o["ffmpeg_location"] = ff

    o["noplaylist"] = not opts.playlist
    if not opts.playlist:
        o["extract_flat"] = "in_playlist"  # a list that ignores noplaylist (a TikTok profile) is only listed
    # Keep going when one item fails: a deleted playlist video is skipped and a subtitle that can't be
    # fetched becomes a warning. run_job reads the captured errors to decide between Done and Error.
    o["ignoreerrors"] = True
    o["outtmpl"] = os.path.join(opts.out_dir.replace("%", "%%"), output_name(opts))

    pps = []
    if opts.mode == "audio":
        o["format"] = "bestaudio/best"
    if opts.mode == "audio" and not opts.parts:
        pp = {"key": "FFmpegExtractAudio", "preferredcodec": opts.audio_format}
        if opts.audio_format != "wav":
            pp["preferredquality"] = opts.audio_bitrate
        pps.append(pp)
    elif opts.mode != "audio" and opts.format_id:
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
    elif opts.mode != "audio":
        cap = QUALITIES.get(opts.quality)
        kind = CODECS.get(opts.codec, "h264")
        # Not HDR, unless there is nothing else (it looks washed out on a normal screen).
        o["format"] = "bv*[dynamic_range=SDR]+ba/b[dynamic_range=SDR]/bv*+ba/b"
        # The same rule as a pick after the lookup (App._apply_versions): the resolution comes first, then
        # H.264 if that resolution has it. The other way round, "Best available" stopped at 1080p.
        sort = [f"res:{cap}"] if cap else []
        if kind == "h264":
            sort = (sort or ["res"]) + ["vcodec:h264", "acodec:aac"]
            o["merge_output_format"] = "mp4"
        if sort:
            o["format_sort"] = sort

    if wanted_subs(opts):  # run_job turns them into .srt (SubtitlesPP)
        o["writesubtitles"] = True
        o["writeautomaticsub"] = True
        o["subtitleslangs"] = wanted_subs(opts)

    if opts.parts:
        o["skip_download"] = True  # yt-dlp only finds the streams and fetches the subtitles; parts.cut does the rest
    else:
        pps.append({"key": "FFmpegMetadata", "add_chapters": True, "add_metadata": True})
    o["postprocessors"] = pps

    if opts.cookies and opts.cookies != "None":
        o["cookiesfrombrowser"] = (opts.cookies,)
    return o


# --------------------------------------------------------------------------- #
# Info lookup (preview card)
# --------------------------------------------------------------------------- #


def refuse_lists(o: dict) -> dict:
    """For a link that turns out to be a list: yt-dlp asks this filter before it reads the entries (which can take
    minutes for a channel) and again before each video of one, so nothing of it is listed or downloaded. Returns a
    dict that holds the list's "title" once it has met one."""
    met: dict = {}

    def no_lists(info, *, incomplete=False):
        whole = "playlist_id" in info and "id" not in info and "url" not in info
        if whole or info.get("playlist_index") is not None:
            met.setdefault("title", info.get("playlist_title") or info.get("playlist"))
            return MANY_VIDEOS
        return None
    o["match_filter"] = no_lists
    return met


def is_list(info: Optional[dict]) -> bool:
    return bool(info) and info.get("_type") in ("playlist", "multi_video")


def fetch_info(url: str, playlist: bool = False, cookies: str = "None") -> dict:
    problem = link_problem(url, playlist)
    if problem:
        raise DownloadError(problem)
    log = CaptureLogger()
    o = base_opts(log)
    met = {} if playlist else refuse_lists(o)
    o.update({"skip_download": True, "noplaylist": not playlist, "extract_flat": "in_playlist"})
    if cookies and cookies != "None":
        o["cookiesfrombrowser"] = (cookies,)
    try:
        with yt_dlp.YoutubeDL(o) as y:
            info = y.extract_info(url, download=False)
            if met:
                info = {"_type": "playlist", "title": met["title"], "entries": []}
            if not info:
                raise DownloadError(log.errors[0] if log.errors else "The site gave no video for this link.")
            boards = small = None
            if not is_list(info) and info.get("duration"):  # pictures for the timeline
                boards = parts_mod.storyboards(info)
                small = None if boards else parts_mod.small_stream(
                    info, lambda u: parts_mod.cookies(y.cookiejar, u, only=("tt_chain_token",)))  # never a sign-in
    except Exception as e:
        e.captured_log = log.messages  # type: ignore[attr-defined]
        raise

    is_pl = is_list(info)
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
            problem = (f"YouTube only offered up to {top}p for this video. If it should have more, sign in "
                       "through your browser (in Settings) or update the engine.")
    return {
        "title": info.get("title") or "Untitled",
        "uploader": info.get("uploader") or info.get("channel") or (entries[0].get("uploader") if entries else "") or "",
        "duration": info.get("duration"),
        "thumbnail": thumb,
        "live": bool(info.get("is_live")),
        "storyboard": boards,
        "small_stream": small,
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
    if v.startswith(("avc", "h264")):
        return "H.264"
    if v.startswith(("vp09", "vp9")):
        return "VP9"
    if v.startswith("av01"):
        return "AV1"
    if v.startswith(("hev", "hvc", "h265", "bytevc1")):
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
    """Group the streams the site offers into one entry per resolution / codec family. "height" is the short
    side, so an upright TikTok of 1080x1920 is listed as 1080p."""
    duration = info.get("duration")
    fmts = [f for f in (info.get("formats") or []) if f.get("ext") != "mhtml" and not f.get("has_drm")]

    def usable(f):
        note = ((f.get("format_note") or "") + " " + (f.get("format") or "")).lower()
        # YouTube Premium streams need a paid account; TikTok's watermarked copy has its logo burnt in, and
        # its "bytevc2" streams don't play anywhere yet.
        return not any(x in note for x in ("premium", "watermark", "unplayable")) \
            and "bytevc2" not in (f.get("vcodec") or "").lower()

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
        key = (short_side(f), fps > 30, fam, hdr)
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
    return fit_picture(im.convert("RGB"), size)


def fit_picture(im, size=(192, 108)):
    """A picture as 16:9. An upright one (a TikTok, a Short) is shown whole in the middle, over a dimmed,
    blurred copy of itself, instead of being cropped to a strip."""
    from PIL import ImageEnhance, ImageFilter

    w, h = im.size
    target = 16 / 9
    if h > w:
        out_w, out_h = size[0] * 2, size[1] * 2
        cover = max(out_w / w, out_h / h)
        back = im.resize((max(1, round(w * cover)), max(1, round(h * cover))))
        left, top = (back.width - out_w) // 2, (back.height - out_h) // 2
        back = back.crop((left, top, left + out_w, top + out_h)).filter(ImageFilter.GaussianBlur(out_w / 40))
        back = ImageEnhance.Brightness(back).enhance(0.45)
        front = im.resize((max(1, round(w * out_h / h)), out_h))
        back.paste(front, ((out_w - front.width) // 2, 0))
        return back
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


SIGN_IN_HINT = "  → Open Settings (the gear), pick your browser under “Sign in through your browser” and try again."


def friendly_error(exc: BaseException) -> str:
    msg = _ANSI.sub("", str(exc))
    msg = re.sub(r"^ERROR:\s*", "", msg).strip()
    low = msg.lower()
    age = ("age-restricted", "age restricted", "confirm your age", "inappropriate for some users",
           "comfortable for some audiences")
    if "dpapi" in low or "could not be decrypted" in low:
        return ("Your browser doesn't let other apps use its sign-in.  → Sign in to the site in Firefox, then open "
                "Settings (the gear) and choose firefox under “Sign in through your browser”.")
    if "cookie" in low and ("could not copy" in low or "permission denied" in low
                            or re.search(r"\blocked\b", low)):
        return ("Your browser keeps its sign-in locked while it is open.  → Close it completely and try again, or "
                "choose firefox under “Sign in through your browser” in Settings (the gear).")
    if "cookies database" in low and "could not find" in low or "failed to load cookies" in low:
        return ("The app couldn't find a sign-in in the browser you chose.  → Open Settings (the gear) and choose the "
                "browser you use, or None, under “Sign in through your browser”.")
    if "sign in to confirm" in low or "not a bot" in low or "log in" in low or any(a in low for a in age):
        return msg.split("\n")[0] + SIGN_IN_HINT
    if "ip address is blocked" in low:
        return ("TikTok is refusing downloads from your internet connection right now.  → Try again later, or "
                "sign in through your browser (in Settings).")
    if "video not available, status code" in low:
        return "TikTok says this video isn't available. It may be private, deleted or blocked in your country."
    if "requested format is not available" in low:
        return "That quality/codec isn't available for this video.  → Try “Best available” or the other codec."
    if "http error 429" in low or "too many requests" in low:
        return "The site says it got too many requests from your connection.  → Wait a while, then try again."
    if "private video" in low or "members-only" in low or "join this channel" in low:
        return msg.split("\n")[0] + SIGN_IN_HINT
    if "unsupported url" in low:
        return "That doesn't look like a link the app can download. Paste a YouTube or TikTok video link."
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
            return f"{short_side(f)}p{fps if fps > 30 else ''} {codec_family(f.get('vcodec'))}"
    for f in fmts or []:
        if _has(f.get("acodec")):
            return f"audio {int(f.get('abr') or 0) or ''}k".strip()
    return ""


def version_note(opts: Options, fmts) -> str:
    """What to say when the version that was picked had gone and yt-dlp took another one. "" when it is the picked
    one, or as good as (another stream of the same size and kind)."""
    gone = "wasn't available any more, so this is"
    v = next((f for f in fmts or [] if _has(f.get("vcodec")) and f.get("height")), None)
    if not opts.format_id or opts.mode == "audio" or opts.playlist or not v \
            or "+".join(str(f.get("format_id")) for f in fmts) == opts.format_id:
        return ""
    if opts.height and short_side(v) != opts.height:
        return f"{opts.height}p {gone} {short_side(v)}p."
    kind = codec_family(v.get("vcodec"))
    if opts.family and kind != opts.family:
        return f"The {opts.family} version {gone} {kind}."
    fps, hdr = int(round(v.get("fps") or 30)), made_hdr(v)
    if opts.fps and (opts.fps > 30) != (fps > 30):
        return f"{opts.fps} frames per second {gone} {fps}."
    if opts.fps and opts.hdr != hdr:
        return f"The {'HDR' if opts.hdr else 'normal'} version {gone} {'HDR' if hdr else 'without HDR'}."
    return ""


def short_side(f: dict) -> Optional[int]:
    """The resolution people name a video by: 1080 for 1920x1080 and for an upright 1080x1920 TikTok
    (yt-dlp's own "res" sort uses the same rule)."""
    h, w = f.get("height"), f.get("width")
    return min(h, w) if h and w else h


class TidyNamePP(PostProcessor):
    """The last step of every download: drop the " [video ID and code]" that kept the file apart while it was being
    made, and name an upright video by its short side ("- 1080p", not "- 1920p"). Subtitle files next to it
    are renamed with it. A file already there is never replaced: the new one becomes "Name (2).mp4".
    A file of a download without a code (saved by 1.9.0 or older) that was already in the folder gets the tidy
    name too."""

    def __init__(self, downloader=None, audio: bool = False, tag: str = "",
                 announce: Callable[[list, dict], None] = lambda moves, info: None,
                 failed: Callable[[], bool] = lambda: False):
        super().__init__(downloader)
        self.failed = failed  # yt-dlp goes on after a step that failed: then the file keeps its name for Try again
        self.audio, self.tag = audio, tag
        self.announce = announce  # hears the renames ([[from, to], …], the video first) just before they happen
        self.final: list[str] = []  # the finished files' paths after renaming
        self.left: list[str] = []  # finished subtitles that couldn't be renamed

    def run(self, info):
        path, vid = info.get("filepath"), info.get("id")
        if not path or not vid or not os.path.isfile(path) or self.failed():
            return [], info
        folder, base = os.path.split(path)
        stem, ext = os.path.splitext(base)
        if self.tag and stem.endswith(f" {self.tag}]") and " [" in stem:
            new = stem[: stem.rindex(" [")]
        elif stem.endswith(f" [{vid}]"):
            new = stem[: -len(f" [{vid}]")]
        else:
            self.final.append(path)
            return [], info  # a name we didn't make (e.g. the ID was changed by Windows' name rules)
        h, w = info.get("height"), info.get("width")
        if not self.audio and h and w and w < h and new.endswith(f" - {h}p"):
            new = new[: -len(f" - {h}p")] + f" - {w}p"
        subs = []
        for s in (info.get("requested_subtitles") or {}).values():
            sp = (s or {}).get("filepath")
            if sp and os.path.isfile(sp) and os.path.dirname(sp) == folder \
                    and os.path.basename(sp).startswith(stem + "."):
                subs.append((s, sp))

        def targets(name):
            return [os.path.join(folder, name + ext)] + [
                os.path.join(folder, name + os.path.basename(sp)[len(stem):]) for _, sp in subs]

        name, n, give_up = new, 2, time.monotonic() + CLEANUP_WAIT
        try:
            while True:
                while any(os.path.exists(t) for t in targets(name)):
                    name = f"{new} ({n})"
                    n += 1
                dest = targets(name)
                self.announce([[path, dest[0]], *([sp, d] for (_, sp), d in zip(subs, dest[1:]))], info)
                try:
                    os.rename(path, dest[0])
                    break
                except FileExistsError:  # another download took that name in this very moment
                    continue
                except PermissionError:  # a virus scanner still reads the new file
                    if time.monotonic() > give_up:
                        raise
                    time.sleep(0.1)
        except OSError as e:
            self.report_warning(f"Could not tidy the file name ({e}); it keeps the video ID.")
            self.final.append(path)
            return [], info
        info["filepath"] = dest[0]
        left = _move_subs([(sp, d) for (_, sp), d in zip(subs, dest[1:])])
        self.left += left
        for (s, sp), d in zip(subs, dest[1:]):
            s["filepath"] = sp if sp in left else d
        self.final.append(dest[0])
        return [], info


def _and(names: list) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def _langs(codes: list) -> str:
    return _and([SUB_LANGS.get(c, c) for c in dict.fromkeys(codes)])


def _move_subs(moves: list) -> list:
    """Give subtitle files their final names. Returns those that couldn't get theirs: they stay as they are."""
    left, give_up = [], time.monotonic() + CLEANUP_WAIT
    for old, new in moves:
        while os.path.isfile(old):
            try:
                os.rename(old, new)
            except PermissionError:  # a virus scanner still reads it
                if time.monotonic() < give_up:
                    time.sleep(0.05)
                    continue
                left.append(old)
                break
            except OSError:  # that name was taken in this very moment
                left.append(old)
                break
    return left


def _left_note(left: list) -> str:
    codes = [m.group(1) for m in (re.search(r"\]\.([\w-]+)\.\w+$", p) for p in left) if m]
    return f"Windows couldn't rename the subtitles in {_langs(codes)}: they have a longer name." if codes else ""


class SubtitlesPP(FFmpegSubtitlesConvertorPP):
    """Turns the subtitles into .srt before the video is downloaded, each on its own, and remembers which ones
    didn't work out: that is never a reason for the video to fail (yt-dlp's own step makes it one)."""

    def __init__(self, downloader=None, wanted: list = (), made: Callable[[str], None] = lambda path: None):
        super().__init__(downloader, format="srt")
        self.wanted, self.made = list(wanted), made
        self.missing: list[str] = []  # the video doesn't have them
        self.failed: list[str] = []  # it has them, but they couldn't be fetched, converted or cut

    def set_downloader(self, downloader):
        super().set_downloader(downloader)
        self._paths = self._determine_executables()  # yt-dlp looks for ffmpeg only once, before it has these settings

    def run(self, info):
        subs, good, done = info.get("requested_subtitles") or {}, {}, []
        self.missing = [x for x in self.wanted if x not in subs]
        self.failed = []
        for lang, sub in subs.items():
            path = (sub or {}).get("filepath")
            try:
                if not path or not os.path.isfile(path):
                    raise OSError("it wasn't downloaded")
                self.made(os.path.splitext(path)[0] + ".srt")
                one = {**info, "requested_subtitles": {lang: sub}}
                old, one = super().run(one)
                sub = one["requested_subtitles"][lang]
                if not os.path.getsize(sub["filepath"]):
                    raise OSError("it is empty")
                good[lang] = sub
                done += old
            except DownloadCancelled:
                raise
            except Exception as e:  # noqa: BLE001 - whatever is wrong with this file (broken XML, ...)
                self.fail(lang, e)
        info["requested_subtitles"] = good or None
        return done, info

    def fail(self, lang: str, why) -> None:
        self.failed.append(lang)
        self.report_warning(f"Unable to download video subtitles for {lang!r}: {why}")

    def note(self) -> str:
        """One sentence for the finished row, or ""."""
        out = []
        if self.missing:
            out.append(f"Subtitles in {_langs(self.missing)} aren't available for this video.")
        if self.failed:
            out.append(f"Subtitles in {_langs(self.failed)} couldn't be downloaded.")
        return " ".join(out)


class PlanPP(PostProcessor):
    """Says which streams are about to be downloaded: yt-dlp leaves that out of the reports on each of them."""

    def __init__(self, downloader=None, plan: Callable[[dict], None] = lambda info: None):
        super().__init__(downloader)
        self.plan = plan

    def run(self, info):
        self.plan(info)
        return [], info


def made_hdr(info: dict) -> bool:
    return any((f.get("dynamic_range") or "SDR") != "SDR" for f in info.get("requested_formats") or [info]
               if _has(f.get("vcodec")))


END_ROUNDING = 1.5  # seconds a site may say a different length for the same video


def cut_parts(opts: Options, info: dict, ydl, tidy: "TidyNamePP", emit, subs_pp: Optional["SubtitlesPP"] = None) -> str:
    """Make the file that holds only the chosen parts (parts.cut), with its subtitles, under its tidy name."""
    length = info.get("duration")
    if length and max(b for _, b in opts.parts) > length + END_ROUNDING:
        raise parts_mod.CutError(f"The part you chose is past the end of this video, which is now "
                                 f"{parts_mod.fmt_time(length)} long. Choose it again.")
    chosen = parts_mod.clean(opts.parts, info.get("duration"))
    if not chosen or len(chosen) != len(opts.parts):
        raise parts_mod.CutError("The part you chose is past the end of this video. Choose it again.")
    ff = find_ffmpeg()
    if not ff:
        raise parts_mod.CutError("ffmpeg is missing, so the video can't be cut. Install YT Downloader again.")
    stem = os.path.splitext(ydl.prepare_filename(info))[0]
    if not parts_mod.own_tag(stem):  # a name that isn't only ours must never be written or cleaned up
        raise parts_mod.CutError("This video's name can't be used for a file. Type another title.")
    ext = opts.audio_format if opts.mode == "audio" else "mp4"
    emit(file=f"{stem}.{ext}")  # lets Cancel and Quit remove its unfinished pieces
    try:
        return _cut_parts(opts, info, ydl, tidy, emit, chosen, ff, stem, subs_pp or SubtitlesPP(ydl))
    except BaseException:
        cleanup_partials([f"{stem}.{ext}"], owned=True)
        raise


def _cut_parts(opts, info, ydl, tidy, emit, chosen, ff, stem, subs_pp) -> str:
    emit(title=info.get("title"), thumb=info.get("thumbnail") or "", duration=parts_mod.total(chosen))

    subs = {}
    subs_pp.missing = list(subs_pp.wanted)
    if subs_pp.wanted and info.get("requested_subtitles"):
        rd, log = dict(info), ydl.params["logger"]
        before = len(log.errors)
        try:
            ydl.process_info(rd)  # with skip_download: only fetches the subtitles and turns them into .srt
        except DownloadError as e:
            log.error(str(e))
        if len(log.errors) > before:  # subtitles that fail never stop the video
            del log.errors[before:]
            subs_pp.failed = [x for x in subs_pp.wanted if x not in subs_pp.missing]
        subs = {k: s for k, s in (rd.get("requested_subtitles") or {}).items()
                if str((s or {}).get("filepath")).endswith(".srt")}
    lengths = None

    def progress(done=None, part=1, eta=None, joining=False, **k):
        nonlocal lengths
        if joining:
            lengths = k.get("lengths")
            emit(status="processing", progress=1.0, stage="Join",
                 detail="Joining the parts…" if len(chosen) > 1 else "Saving…")
            return
        now = time.monotonic()
        if done and now - progress.last < PROGRESS_EVERY:
            return
        progress.last = now
        emit(status="downloading", progress=done, detail=f"Part {part} of {len(chosen)}", speed="", eta=eta,
             item=[part, len(chosen)] if len(chosen) > 1 else None)
    progress.last = 0.0

    path = parts_mod.cut(ff, info, chosen, stem, progress=progress,
                         cookie_for=lambda u: parts_mod.cookies(ydl.cookiejar, u),
                         open_url=lambda u, headers: ydl.urlopen(Request(u, headers=headers)),
                         audio=(opts.audio_format, opts.audio_bitrate) if opts.mode == "audio" else None)
    kept = {}
    for lang, s in subs.items():
        sp = (s or {}).get("filepath")
        if not sp or not os.path.isfile(sp):
            continue
        try:
            with open(sp, encoding="utf-8", errors="replace") as f:
                text = parts_mod.cut_srt(f.read(), chosen, lengths)
            if text:
                with open(sp, "w", encoding="utf-8") as f:
                    f.write(text)
                kept[lang] = {"filepath": sp}
            else:
                os.remove(sp)  # nothing is said in these parts
        except OSError as e:
            subs_pp.fail(lang, f"could not be cut ({e})")
    tidy.run({"filepath": path, "id": re.search(r" \[([^\[\]]*)\]$", stem).group(1), "height": info.get("height"),
              "width": info.get("width"), "requested_subtitles": kept})
    done = tidy.final[-1] if tidy.final else path
    if done != path:  # subtitles that couldn't be converted or cut
        cleanup_tag([os.path.dirname(path)], parts_mod.own_tag(stem), keep=[done, *tidy.left])
    return done


Emit = Callable[..., None]
SUB_EXTS = (".vtt", ".srt", ".ass", ".ttml", ".srv1", ".srv2", ".srv3", ".json3", ".lrc")
PROGRESS_EVERY = 0.2  # seconds between progress updates


class _OtherStream(Exception):
    """The site now gives another file at the address of a half-finished download."""


def _identity(f: dict) -> list:
    """What tells one of the site's streams from another. YouTube's addresses also say which making of it this is
    (lmt) and its language or sound treatment (xtags): it sometimes makes a stream again, under the same number."""
    return [str(f.get(k)) for k in ("format_id", "ext", "vcodec", "acodec", "width", "height")] + [
        "=".join(x) for x in sorted(set(re.findall(r"[?&/](lmt|xtags)[=/]([^&/]+)", f.get("url") or "")))]


def _read_note(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _write_note(path: str, what: dict) -> None:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(what, f)


def _same_streams_only(ydl, info: dict) -> None:
    """A failed download can have left its complete video, which yt-dlp then takes as it is. Only right when it was
    made of the streams that are chosen now; otherwise it goes. (Before anything is downloaded.)"""
    stem = os.path.splitext(ydl.prepare_filename(info))[0]
    now = {"streams": [_identity(f) for f in info.get("requested_formats") or [info]]}
    if _read_note(stem + ".src") != now:
        for p in glob.glob(glob.escape(stem) + ".*"):
            if "." not in p[len(stem) + 1:] and not p.endswith((".src", *SUB_EXTS)):
                os.remove(p)
        _write_note(stem + ".src", now)


def _keep_streams_apart(ydl, tag: str, st: dict, tell: Callable[[str], None]) -> None:
    """Every file yt-dlp downloads goes through ydl.dl: it is told to the app first, and an unfinished one is only
    continued when it is still the same stream. Which stream it was is written next to it (".src"): after a long
    pause the version may be gone and another one, with the same file name, taken in its place."""
    real = getattr(ydl, "dl", None)
    if real is None:
        return

    def restart(name: str) -> None:
        for p in [name, name + ".part", name + ".ytdl", *glob.glob(glob.escape(name) + ".part-Frag*")]:
            if os.path.exists(p):
                os.remove(p)

    def dl(name, info, subtitle=False, test=False):
        tell(name)
        if subtitle or test or not tag:
            return real(name, info, subtitle=subtitle, test=test)
        note = name + ".src"
        now = {"stream": _identity(info), "size": info.get("filesize"), "total": None}
        old = _read_note(note)
        if "adopted" in old:
            same = old["adopted"] == now["stream"][0]
        else:
            same = old.get("stream") == now["stream"] and (
                not old.get("size") or not now["size"] or old["size"] == now["size"])
        if same and not (os.path.isfile(name) and not os.path.getsize(name)):
            now["total"] = old.get("total")
        else:
            restart(name)

        def total(size: int) -> None:
            if now["total"] is None:
                now["total"] = size
                _write_note(note, now)
            elif now["total"] != size:
                raise _OtherStream
        _write_note(note, now)
        st["total"] = total
        try:
            try:
                return real(name, info, subtitle=subtitle, test=test)
            except _OtherStream:
                pass
            except HTTPError as e:
                # 416: the unfinished file is as long as the stream now is, or longer. yt-dlp gives up there.
                if e.status != 416 or not os.path.isfile(name + ".part"):
                    raise
            gc.collect()  # lets go of the file yt-dlp was writing
            restart(name)
            now["total"] = None
            return real(name, info, subtitle=subtitle, test=test)
        finally:
            st["total"] = None
    ydl.dl = dl


# yt-dlp's words for trouble with the subtitles of a video that is itself complete.
_SUBS_TROUBLE = re.compile(r"unable to download video subtitles|preprocessing:|converting subtitles", re.I)


def run_job(job: Job, emit: Emit) -> None:
    """Blocking. Reports progress through emit(**fields); never raises."""
    cancel, opts, tag = job.cancel, job.opts, job_tag(job.opts)
    # plan: the streams of this video in the order they come; idx: the one arriving now; top: the bar never goes back
    st = {"pi": None, "name": None, "idx": -1, "last": None, "desc": "", "title": None, "t": 0.0, "plan": None,
          "top": 0.0, "total": None, "ending": None}
    log = CaptureLogger()
    told: set = set()

    def tell(path: str) -> None:
        if path and path not in told:
            told.add(path)
            emit(file=path)  # lets Cancel and Quit remove this file's unfinished pieces

    def plan(info: dict, ydl=None) -> None:
        if ydl and tag:
            _same_streams_only(ydl, info)
        fmts = info.get("requested_formats") or [info]
        st.update(plan=[{"id": str(f.get("format_id")), "size": _fsize(f, info.get("duration")),
                         "word": "video" if _has(f.get("vcodec")) else "audio"} for f in fmts],
                  desc=describe_streams(fmts), name=None, idx=-1, top=0.0)

    def hook(d: dict) -> None:
        if cancel is not None and cancel.is_set():
            raise DownloadCancelled("Cancelled")
        info = d.get("info_dict") or {}
        fname = d.get("filename") or ""
        if fname.lower().endswith(SUB_EXTS):
            return tell(fname)  # subtitle files would otherwise count as the "video" stream in the progress bar
        if st["total"] and d.get("total_bytes"):
            st["total"](d["total_bytes"])
        # A playlist's row keeps the playlist's name (not each video's) and shows no single video's length.
        in_list = opts.playlist and (info.get("playlist_title") or info.get("playlist"))
        name = in_list or info.get("title")
        if name and name != st["title"]:
            st["title"] = name
            emit(title=name, thumb=info.get("thumbnail") or "", duration=0 if in_list else info.get("duration") or 0)
        pi = info.get("playlist_index") or 1
        cnt = info.get("n_entries") or info.get("playlist_count") or 1
        if pi != st["pi"]:
            st.update(pi=pi, name=None, idx=-1, top=0.0)
        if not st["plan"] or info.get("requested_formats") and len(st["plan"]) == 1:
            was = {k: st[k] for k in ("name", "idx", "top")}
            plan(info)
            st.update(was)
        streams = st["plan"]
        if fname != st["name"]:
            st["name"] = fname
            ids = [x["id"] for x in streams]
            st["idx"] = ids.index(str(info.get("format_id"))) if str(info.get("format_id")) in ids else st["idx"] + 1
            tell(fname)
        i = min(st["idx"], len(streams) - 1)

        def reached(frac: float) -> float:
            """How far this video is, all its streams together."""
            sizes = [x["size"] for x in streams]
            if not all(sizes):  # not known: the picture is nearly always most of it
                sizes = [9 if x["word"] == "video" else 1 for x in streams]
            st["top"] = max(st["top"], min(1.0, (sum(sizes[:i]) + sizes[i] * frac) / sum(sizes)))
            return st["top"]

        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            done = d.get("downloaded_bytes") or 0
            frac = min(1.0, done / total) if total else 0.0
            now = time.monotonic()
            if now - st["t"] < PROGRESS_EVERY and frac < 1.0:
                return  # at most a few redraws a second
            st["t"] = now
            if total:
                streams[i]["size"] = total
            here, speed, eta = reached(frac), d.get("speed"), d.get("eta")
            if len(streams) > 1 and all(x["size"] for x in streams):  # of everything, not of this stream alone
                total = sum(x["size"] for x in streams)
                eta = (sum(x["size"] for x in streams[i:]) - done) / speed if speed else None
            bits = []
            if st["desc"]:
                bits.append(st["desc"])
            if cnt > 1:
                bits.append(f"item {pi}/{cnt}")
            if len(streams) > 1:
                bits.append(streams[i]["word"])
            bits.append(f"{here * 100:.0f}%")
            if speed:
                bits.append(fmt_speed(speed))
            if eta is not None:
                bits.append(f"ETA {fmt_duration(eta) or '0:00'}")
            if total:
                bits.append(fmt_size(total))
            emit(status="downloading", progress=((pi - 1) + here) / cnt, detail=" · ".join(bits),
                 speed=fmt_speed(speed), eta=eta, item=[pi, cnt] if cnt > 1 else None)
        elif d["status"] == "finished":
            reached(1.0)
            if fname or info.get("filepath"):
                st["last"] = fname or info["filepath"]

    def pp_hook(d: dict) -> None:
        if cancel is not None and cancel.is_set():
            raise DownloadCancelled("Cancelled")
        pp = d.get("postprocessor", "")
        info = d.get("info_dict") or {}
        if d["status"] == "started":
            # (A conversion counts even when its source was already here: Cancel must know about it.)
            if st["idx"] < 0 and pp != "ExtractAudio":
                return  # steps that run before the download (e.g. preparing subtitles): the row stays on "Starting"
            label = {
                "Merger": "Merging video + audio…",
                "ExtractAudio": "Converting audio…",
                "MoveFiles": "Finishing…",
                "TidyName": "Finishing…",
            }.get(pp, "Processing…")
            emit(status="processing", detail=label, stage=pp)
        elif d["status"] == "finished" and info.get("filepath"):
            st["last"] = info["filepath"]

    subs = SubtitlesPP(wanted=wanted_subs(opts), made=tell)

    def ending(info: dict, path: str, dest: str) -> dict:
        """The last report of one finished video, the file at `path`, which people will see as `dest`."""
        rd = (info.get("requested_downloads") or [info])[0]
        fmts = rd.get("requested_formats") or [rd]
        what = describe_streams(fmts)
        if opts.parts:  # what was made, not what it was made from
            what = "" if opts.mode == "audio" else re.sub(
                r" (VP9|AV1|H\.26\d)$", lambda m: " H.265" if made_hdr(info) else " H.264", what)
        size = fmt_size(os.path.getsize(path))
        word = "Already in folder" if log.already and not opts.resumed and not tag else "Done"
        note = " ".join(x for x in (version_note(opts, fmts), subs.note(), _left_note(tidy.left)) if x)
        return {"status": "done", "progress": 1.0, "detail": " · ".join(x for x in (word, what, size) if x),
                "filepath": dest, "size": size, **({"note": note} if note else {})}

    def trouble() -> list:
        """ignoreerrors is on, so failures arrive as captured errors instead of exceptions."""
        return [e for e in log.errors if not (subs.wanted and _SUBS_TROUBLE.search(e))]

    def broken() -> bool:  # (one video of a playlist says nothing about the others)
        path = st["last"]
        return not opts.playlist and bool(trouble() or path and os.path.isfile(path) and not os.path.getsize(path))

    def announce(moves: list, info: dict) -> None:
        # If the app stops this helper right after the rename, it knows from this that the video is finished.
        if not opts.playlist:
            st["ending"] = ending(info if not opts.parts else st["info"], *moves[0])
        emit(moves=moves, ending=st["ending"])

    try:
        problem = link_problem(job.url, opts.playlist)
        if problem:
            raise DownloadError(problem)
        os.makedirs(opts.out_dir, exist_ok=True)
        ydl_opts = build_ydl_opts(opts)
        ydl_opts["progress_hooks"] = [hook]
        ydl_opts["postprocessor_hooks"] = [pp_hook]
        ydl_opts["logger"] = log
        met = {} if opts.playlist else refuse_lists(ydl_opts)
        emit(status="fetching", detail="Reading video info…")
        tidy = TidyNamePP(audio=opts.mode == "audio", tag=tag, announce=announce, failed=broken)
        cut_only = bool(opts.parts)
        if cut_only and opts.playlist:
            raise parts_mod.CutError("Parts can only be taken from a single video.")
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            literal_names(ydl)
            _keep_streams_apart(ydl, tag, st, tell)
            if subs.wanted:
                ydl.add_post_processor(subs, when="before_dl")
            if cut_only:
                info = st["info"] = ydl.extract_info(job.url, download=False)
                if info and not is_list(info) and not log.errors:
                    st["last"] = cut_parts(opts, info, ydl, tidy, emit, subs)
            else:
                ydl.add_post_processor(PlanPP(plan=lambda i: plan(i, ydl)), when="before_dl")
                ydl.add_post_processor(tidy, when="after_move")
                info = ydl.extract_info(job.url, download=True)
        if cancel is not None and cancel.is_set():
            raise DownloadCancelled("Cancelled")
        if not opts.playlist and (met or is_list(info)):
            # A link that turned out to be a list (a TikTok profile behind a short link, a channel); nothing was
            # downloaded. Added before its lookup finished, so nobody was told.
            raise DownloadError(MANY_VIDEOS)
        errors = trouble()
        if subs.wanted and not subs.failed:  # trouble yt-dlp had itself
            text = "\n".join(m for m in log.messages if _SUBS_TROUBLE.search(m))
            subs.failed = [x for x in subs.wanted if re.search(rf"subtitles for '{re.escape(x)}'", text)] or (
                [x for x in subs.wanted if x not in subs.missing] if text else [])
        if is_list(info):
            entries = list(info.get("entries") or [])
            # yt-dlp also returns the entries whose download failed: only finished files count.
            failed = len(entries) - sum(1 for f in set(tidy.final) if os.path.isfile(f) and os.path.getsize(f))
            if failed >= len(entries):
                raise DownloadError(errors[0] if errors else "None of the playlist's videos could be downloaded.")
            words = ["Done", f"{len(entries) - failed} of {len(entries)} videos"]
            if failed:
                words.append(f"{failed} unavailable")
            if log.already and not opts.resumed and not tag:
                words.append(f"{log.already} already in folder")
            if subs.failed:
                words.append("subtitles unavailable")
            last = {"status": "done", "progress": 1.0, "detail": " · ".join(words),
                    "filepath": tidy.final[-1] if tidy.final else opts.out_dir, "size": ""}
        else:
            if not info or errors:
                raise DownloadError(errors[0] if errors else "The download didn't finish.")
            if not cut_only:
                rd = (info.get("requested_downloads") or [{}])[0]
                st["last"] = rd.get("filepath") or info.get("filepath") or st["last"]
                if tidy.final:
                    st["last"] = tidy.final[-1]  # the name without the video ID
            if not st["last"] or not os.path.isfile(st["last"]) or not os.path.getsize(st["last"]):
                raise DownloadError("The download ended without a file. Try again.")
            last = ending(info, st["last"], st["last"])  # again: now the subtitles have been renamed too
        if tag:  # what is left of it: notes on its streams, subtitles that didn't work out
            cleanup_tag(_folders(opts, told), tag, keep=[st["last"], *tidy.final, *tidy.left])
        emit(**last, problems=list(log.messages))
    except DownloadCancelled:
        emit(status="cancelled", detail="Cancelled")
    except Exception as e:  # noqa: BLE001 - surface anything to the UI instead of dying silently
        if cancel is not None and cancel.is_set():
            return emit(status="cancelled", detail="Cancelled")
        if not isinstance(e, (parts_mod.CutError, DownloadError)) and trouble():
            e = DownloadError(trouble()[0])  # what went wrong first; the exception only came of it
        emit(status="error", detail=str(e) if isinstance(e, parts_mod.CutError) else friendly_error(e),
             problems=list(log.messages))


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


def start_helper(args: list, **kw) -> subprocess.Popen:
    """Start this app as a helper (`args`: ["--job", …] or ["--probe", …]). It and everything it starts end with
    this process, even after a crash. Keep the Popen object for as long as the helper runs."""
    return winjob.start(child_cmd() + args, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=app_dir(),
                        creationflags=NO_WINDOW, **kw)


def kill_tree(proc: subprocess.Popen) -> bool:
    """Stop a helper process and everything it started (ffmpeg, deno). True when all of it is gone."""
    group, killed = getattr(proc, "group", None), True
    if group is not None:
        group.end()
    elif proc.poll() is None:
        try:
            if sys.platform == "win32":
                killed = subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True,
                                        timeout=10, creationflags=NO_WINDOW).returncode == 0
        except Exception:  # noqa: BLE001
            killed = False
        if not killed or sys.platform != "win32":
            try:
                proc.kill()
            except OSError:
                pass
    end = time.monotonic() + 5
    while proc.poll() is None or group is not None and group.running():
        if time.monotonic() > end:
            return False
        time.sleep(0.02)
    return killed


_STREAM_RE = re.compile(r"\.f[\w-]+\.\w+$")  # "Title [id].f137.mp4": one stream, before merging


CLEANUP_WAIT = 3.0  # seconds to keep trying to remove files that are still open


def _remove(path: str, give_up: float, removed: list) -> None:
    while os.path.isfile(path):
        try:
            os.remove(path)
            removed.append(path)
        except OSError:  # a stopped ffmpeg can hold its files open for a moment longer
            if time.monotonic() > give_up:
                return
            time.sleep(0.05)


def _inside(path: str, folder: str) -> bool:
    try:
        a, b = (os.path.normcase(os.path.abspath(x)) for x in (path, folder))
        return bool(folder) and os.path.commonpath([a, b]) == b and a != b
    except ValueError:  # another drive, or not a path at all
        return False


def _folders(opts: Options, files) -> list:
    """Where a download keeps its files: its folder, and for a playlist the one inside it."""
    sub = {os.path.dirname(os.path.abspath(f)) for f in files if isinstance(f, str) and _inside(f, opts.out_dir)}
    return list(dict.fromkeys([opts.out_dir, *sorted(sub)])) if opts.out_dir else []


def cleanup_tag(folders, tag: str, keep=()) -> list[str]:
    """Remove every file with this download's own code in its name: whatever it left, and nothing else."""
    removed: list[str] = []
    give_up = time.monotonic() + CLEANUP_WAIT
    keep = {os.path.normcase(os.path.abspath(p)) for p in keep if p}
    # "Title [ID code]" and an ending of a download: .f137.mp4.part, .temp.2.mov, .en.vtt, .mp4.src, ...
    kinds = "|".join((*MEDIA_EXTENSIONS.video, *MEDIA_EXTENSIONS.audio, *(x[1:] for x in SUB_EXTS), "dfxp", "tt", "sbv",
                      "json", "xml", "ts", "unknown_video", "src"))
    ours = re.compile(rf" \[.* {re.escape(tag)}\](?:\.temp\.txt|(?:\.f[\w-]+)?(?:\.temp)?(?:\.[\w-]+)?\.(?:{kinds})"
                      r"(?:\.part|\.part-Frag\d+(?:\.part)?|\.ytdl|\.src)*)$", re.I)
    for folder in folders:
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            path = os.path.join(folder, name)
            if tag and ours.search(name) and os.path.normcase(os.path.abspath(path)) not in keep:
                _remove(path, give_up, removed)
    return removed


def cleanup_partials(files, owned: bool = False) -> list[str]:
    """Remove the unfinished pieces of a stopped download that has no code of its own (1.9.0 and older; the others:
    cleanup_tag). Only names derived from the files this job itself was downloading are touched; finished downloads
    are never removed. `owned`: a job that makes parts of a video; its names carry a code until they are finished,
    so all of them go."""
    removed: list[str] = []
    give_up = time.monotonic() + CLEANUP_WAIT

    def rm(path: str) -> None:
        _remove(path, give_up, removed)

    for f in dict.fromkeys(files or []):
        e = glob.escape(f)
        if owned:
            mine = os.path.splitext(f)[0]
            if parts_mod.own_tag(mine):
                for p in glob.glob(glob.escape(mine) + ".*"):
                    rm(p)
            continue
        for p in [f + ".part", f + ".ytdl", *glob.glob(e + ".part-Frag*")]:
            rm(p)
        if f.lower().endswith(SUB_EXTS):
            continue
        stem = _STREAM_RE.sub("", f) if _STREAM_RE.search(f) else os.path.splitext(f)[0]
        if _STREAM_RE.search(f):
            rm(f)  # a single stream waiting to be merged
        for p in glob.glob(glob.escape(stem) + ".temp.*"):
            rm(p)  # merge / metadata output being written
    return removed


def _old_files(job: Job) -> list:
    """The files of a download without a code of its own (1.9.0 or older) that its row knows. The names come from
    queue.json, which may be damaged: only names such a download makes count, in its own folder and (where the link
    tells) of its own video."""
    vid = "" if job.opts.playlist else same_video(job.url)
    vid = re.escape(vid.split(":", 1)[1]) if vid.startswith(("youtube:", "tiktok:")) else r"[^\[\]]+"
    ours = re.compile(r" \[" + vid + r"(?: p[0-9a-f]{12})?\]\.[^\[\]\\/]+$")
    return [f for f in dict.fromkeys(x for x in job.files if isinstance(x, str))
            if _inside(f, job.opts.out_dir) and ours.search(f)]


def adopt_old_files(job: Job) -> bool:
    """Give a download saved by 1.9.0 or older (no code) a code of its own, and its unfinished files with it:
    "Title [ID].f137.mp4.part" becomes "Title [ID code].f137.mp4.part", so that it goes on from there. For a job that
    isn't running; save the list afterwards. False: it had a code already.
    A complete "Title [ID].mp3" (or .mp4, .srt, ...) stays as it is: it may be a finished one from long ago. What
    can't be renamed stays too, and that stream starts again."""
    o = job.opts
    if job_tag(o):
        return False
    files = _old_files(job)
    codes = [c for c in (parts_mod.own_tag(os.path.splitext(f)[0]) for f in files) if c]
    o.tag = codes[-1] if o.parts and codes else new_tag()  # parts had a code in their names before
    if o.parts:
        return True
    new = {}
    for f in files:
        at = f.rindex("]")
        stem, name = f[:at], f"{f[:at]} {o.tag}{f[at:]}"
        new[f] = name
        stream = re.match(r"\]\.f([\w-]+)\.\w+$", f[at:])
        old = [f + ".part", f + ".ytdl", *glob.glob(glob.escape(f) + ".part-Frag*"),
               *glob.glob(glob.escape(stem) + "].temp.*")] + ([f] if stream else [])
        for path in old:
            try:
                os.rename(path, stem + " " + o.tag + path[at:])
            except OSError:  # not there, or in use
                pass
        if stream:
            try:  # all that is known about it; see _keep_streams_apart
                _write_note(name + ".src", {"adopted": stream.group(1)})
            except OSError:
                pass
    job.files = [new.get(f, f) for f in job.files]
    return True


class JobProcess:
    """One download running in a helper process. run() blocks (call it from a worker thread);
    stop() can be called from any thread, at any moment."""

    def __init__(self, job: Job) -> None:
        self.job = job
        self.proc: Optional[subprocess.Popen] = None
        self.files: list[str] = list(job.files)
        self.stage: Optional[str] = None
        self.stopped = False
        self.paused = False  # stopped by Pause: keep the unfinished files so Resume can continue them
        self.cleaned = False
        self.finished: Optional[dict] = None  # the last report of a download that was completed
        self._moves: list = []  # the renames that finish it, told by the helper just before it makes them
        self._ending: Optional[dict] = None  # its last report, if the first of those was made
        self._lock = threading.Lock()

    def run(self, emit: Emit) -> None:
        spec, final, gone = None, None, True
        if adopt_old_files(self.job):  # the app has done that already when it opened; never run without a code
            self.files = list(self.job.files)
        if self.job.opts.parts and self.files:  # an earlier run that was cut short: this one starts over
            self._sweep()
            self.files = []
        try:  # everything, the job file too: on a full disk the row must say so, not wait for ever
            fd, spec = tempfile.mkstemp(prefix="ytdl_job_", suffix=".json")
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"url": self.job.url, "opts": asdict(self.job.opts)}, f)
            with self._lock:
                # Stopped before it began: no helper; the end of this method reports it and cleans up.
                if not (self.stopped or (self.job.cancel is not None and self.job.cancel.is_set())):
                    self.proc = start_helper(["--job", spec], stdout=subprocess.PIPE)
            for raw in self.proc.stdout if self.proc else ():
                try:
                    k = json.loads(raw)
                except ValueError:
                    continue
                if "moves" in k:
                    self._moves, self._ending = k.pop("moves"), k.pop("ending", None)
                if "file" in k:
                    f = k.pop("file")
                    if f not in self.files:
                        self.files.append(f)
                    self.stage = None  # a playlist's next item
                if "stage" in k:
                    # Once converting, always converting: Cancel ends ffmpeg first, and in its last moments the
                    # helper can still report its next step, which made the clean-up leave the song behind.
                    stage = k.pop("stage")
                    if self.stage != "ExtractAudio":
                        self.stage = stage
                if k.get("status") in TERMINAL:
                    final = k
                elif k:
                    emit(**k)
            if self.proc:
                self.proc.wait()
                gone = kill_tree(self.proc)  # whatever it started has to be gone before its files are looked at
        except Exception as e:  # noqa: BLE001
            final = final or {"status": "error", "detail": f"The download couldn't start ({e})."}
        finally:
            try:
                if spec:
                    os.remove(spec)
            except OSError:
                pass
        cancelled = self.job.cancel is not None and self.job.cancel.is_set()
        if not (final and final.get("status") == "done"):
            final = self._settle() or final
        if final and final.get("status") == "done":
            self.finished = final
            self.paused = False
            emit(**final)  # it finished just before Pause or Cancel arrived: the file is complete
        elif not gone and (self.stopped or cancelled):  # something of it still runs, and may still write: say so, and keep the files for a later try
            emit(status="error", detail="This download couldn't be stopped completely. Its unfinished files are still in "
                                        "the folder.")
        elif self.paused and not cancelled:
            emit(status="paused", detail="Paused")
        elif self.stopped or cancelled:
            self.cleanup()
            emit(status="cancelled", detail="Cancelled")
        elif final:
            emit(**final)
        else:
            if self.job.opts.parts:  # the helper died: nothing of it can be continued
                self.cleanup()
            code = self.proc.returncode if self.proc else "?"
            emit(status="error", detail=f"The download stopped unexpectedly (code {code}). Press Retry.")

    def _settle(self) -> Optional[dict]:
        """The helper ended without its last report. If its video had got its final name by then, the download is
        finished all the same: do what was left and return that report. (The name was free and the file moves there
        in one step, so: the old name gone and the new one there means that it was renamed.)"""
        if not self._moves or os.path.exists(self._moves[0][0]) or not os.path.isfile(self._moves[0][1]):
            return None
        left, end = _move_subs(self._moves[1:]), self._ending  # its subtitles
        if end:
            note = " ".join(x for x in (end.get("note"), _left_note(left)) if x)
            self._sweep(keep=[end["filepath"], *left])
            end = {**end, **({"note": note} if note else {})}
        return end

    def stop(self, pause: bool = False) -> bool:
        """Stop the download, including a merge or conversion in progress. pause=True keeps its
        unfinished files (yt-dlp continues them when the same job runs again). True when it has really stopped."""
        with self._lock:
            self.stopped = True
            self.paused = pause
            proc = self.proc
        return kill_tree(proc) if proc is not None else True

    def cleanup(self) -> list[str]:
        """Remove the unfinished files of a job that isn't running; it may be one from an earlier start of the app."""
        if self.cleaned or self.finished:
            return []
        self.cleaned = True
        return self._sweep()

    def _sweep(self, keep=()) -> list[str]:
        o, tag = self.job.opts, job_tag(self.job.opts)
        if tag:
            return cleanup_tag(_folders(o, self.files), tag, keep=keep)
        files = [f for f in _old_files(Job(0, self.job.url, o, files=self.files)) if f not in keep]
        if o.parts:
            return cleanup_partials(files, owned=True)
        return cleanup_partials(files)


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
