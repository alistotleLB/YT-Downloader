"""Checks for engine.py. No window opens.

    .venv\\Scripts\\python.exe tests\\check_engine.py              all offline checks (no internet)
    .venv\\Scripts\\python.exe tests\\check_engine.py --only names one check
    .venv\\Scripts\\python.exe tests\\check_engine.py --live       also real downloads from YouTube and TikTok (needs internet)
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import procs  # noqa: E402
import yt_dlp  # noqa: E402

import engine  # noqa: E402
from engine import Job, Options  # noqa: E402

CHECKS = {}
TMP = tempfile.mkdtemp(prefix="ytdl_checks_")
atexit.register(shutil.rmtree, TMP, True)  # leave nothing behind


def check(fn):
    CHECKS[fn.__name__] = fn
    return fn


def file_name(opts: Options, **info) -> str:
    base = {"id": "abc123", "title": "Same title", "ext": "mp4", "height": 1080}
    base.update(info)
    o = engine.build_ydl_opts(opts)
    with yt_dlp.YoutubeDL({"outtmpl": o["outtmpl"], "quiet": True, "windowsfilenames": True}) as y:
        return os.path.basename(y.prepare_filename(base)) if not opts.playlist else \
            os.path.relpath(y.prepare_filename(base), opts.out_dir)


@check
def names():
    v = Options(out_dir="X:/out")
    a, b = file_name(v), file_name(v, height=720)
    assert a == "Same title - 1080p [abc123].mp4", a
    assert a != b, "two qualities of one video must not share a file name"
    assert file_name(v) != file_name(v, id="zzz999"), "two videos with one title must not share a file name"
    assert file_name(v, height=None) == "Same title [abc123].mp4"
    au = Options(out_dir="X:/out", mode="audio")
    assert file_name(au, ext="mp3") == "Same title [abc123].mp3"
    pl = Options(out_dir="X:/out", playlist=True)
    p = file_name(pl, playlist_title="My list", playlist_index=7)
    assert p == os.path.join("My list", "007 - Same title - 1080p [abc123].mp4"), p
    assert file_name(pl) == "Same title - 1080p [abc123].mp4", "a single video with Whole playlist ticked"
    long = file_name(pl, playlist_title="L" * 200, playlist_index=1)
    assert len(long.split(os.sep)[0]) == 80, long
    # Your own title (the Title box): still keeps the height and the video ID, never makes a folder.
    own = Options(out_dir="X:/out", title='My cut: "take 2" 100% / final.')
    assert file_name(own) == "My cut take 2 100% final - 1080p [abc123].mp4", file_name(own)
    assert file_name(Options(out_dir="X:/out", mode="audio", title="Song"), ext="mp3") == "Song [abc123].mp3"
    p = file_name(Options(out_dir="X:/out", playlist=True, title="Ignored"), playlist_title="L", playlist_index=1)
    assert p == os.path.join("L", "001 - Same title - 1080p [abc123].mp4"), p
    assert engine.safe_title("  ..  ") == "" and len(engine.safe_title("é" * 200).encode()) <= 150


@check
def options():
    o = engine.build_ydl_opts(Options(out_dir="X:/out"))
    assert o["ignoreerrors"] is True
    assert o["noplaylist"] is True, "a video link that is part of a Mix or playlist downloads just that video"
    assert "cookiesfrombrowser" not in o
    o = engine.build_ydl_opts(Options(out_dir="X:/out", cookies="firefox"))
    assert o["cookiesfrombrowser"] == ("firefox",), "Sign in through your browser"
    pick = Options(out_dir="X:/out", format_id="137+140", merge="mp4", height=1080, family="H.264")
    o = engine.build_ydl_opts(pick)
    assert o["format"] == "137+140/bv*+ba/b"
    assert o["format_sort"] == ["vcodec:h264", "res:1080", "acodec:aac"], o["format_sort"]
    o = engine.build_ydl_opts(Options(out_dir="X:/out", format_id="313+251", height=2160, family="VP9"))
    assert o["format_sort"] == ["res:2160"]
    o = engine.build_ydl_opts(Options(out_dir="X:/out", subtitles=True, sub_langs=["fr", "de", "xx"]))
    assert o["subtitleslangs"] == ["fr", "de"], o["subtitleslangs"]
    o = engine.build_ydl_opts(Options(out_dir="X:/out", subtitles=True, sub_langs=[]))
    assert o["subtitleslangs"] == ["en"]


@check
def quality_before_lookup():
    """Added before its lookup finished: yt-dlp's own choice from the menus, with the same rule as a pick
    after the lookup (the resolution first, then H.264 if that resolution has it)."""
    def f(fid, vcodec, h, **kw):
        return {"format_id": fid, "url": "http://127.0.0.1/" + fid, "ext": "mp4", "vcodec": vcodec, "acodec": "none",
                "height": h, "width": h * 16 // 9, "protocol": "https", "tbr": h, **kw}
    fmts = [f("137", "avc1.640028", 1080), f("248", "vp09.00.40.08", 1080), f("136", "avc1.4d401f", 720),
            f("313", "vp09.00.50.08", 2160),
            {"format_id": "140", "url": "http://127.0.0.1/a", "ext": "m4a", "vcodec": "none",
             "acodec": "mp4a.40.2", "abr": 128, "protocol": "https"}]

    def picked(**opt):
        o = engine.build_ydl_opts(Options(out_dir="X:/out", **opt))
        with yt_dlp.YoutubeDL({"quiet": True, "no_warnings": True, "simulate": True,
                               **{n: o[n] for n in ("format", "format_sort") if n in o}}) as y:
            r = y.process_ie_result({"id": "x", "title": "T", "extractor": "t", "extractor_key": "T",
                                     "webpage_url": "http://127.0.0.1/", "formats": [dict(x) for x in fmts]},
                                    download=False)
        return r["format_id"]
    best = "Highest quality · VP9/AV1"
    assert picked(quality="Best available") == "313+140", "Always pick the highest quality stopped below 2160p"
    assert picked(quality="Best available", codec=best) == "313+140"
    assert picked(quality="2160p (4K)") == "313+140"
    assert picked(quality="1080p") == "137+140", "H.264 at 1080p, the best for editing"
    assert picked(quality="1080p", codec=best) == "248+140"
    assert picked(quality="720p") == "136+140"
    hdr = dict(f("337", "vp09.02.51.10", 2160), dynamic_range="HDR10")
    fmts.append(hdr)
    assert picked(quality="Best available", codec=best) == "313+140", "HDR picked although there is a normal version"
    fmts[:] = [hdr, fmts[4]]
    assert picked(quality="Best available") == "337+140", "only HDR there: better than nothing"


@check
def table():
    t = engine.format_table_text({"formats": [{"format_id": "1", "ext": None, "vcodec": "avc1", "height": 720}]})
    assert "720p" in t


@check
def playlist_links():
    # Playlists are switched off for now: only a link to a whole playlist is turned away.
    for u in ("https://www.youtube.com/playlist?list=PL1", "https://m.youtube.com/playlist?list=PL1",
              "https://www.youtube.com/watch?list=PL1"):
        assert engine.is_playlist_link(u), u
    for u in ("https://www.youtube.com/watch?v=abc&list=RDabc", "https://youtu.be/abc?list=PL1",
              "https://www.youtube.com/watch?v=abc", "https://www.youtube.com/shorts/abc", "https://example.com/playlist?list=1"):
        assert not engine.is_playlist_link(u), u


@check
def names_date():
    d = Options(out_dir="X:/out", date_in_name=True)
    a = file_name(d, upload_date="20261203")
    assert a == "2026-12-03 - Same title - 1080p [abc123].mp4", a
    assert file_name(d) == "Same title - 1080p [abc123].mp4", "no date from the site: no date in the name"
    au = file_name(Options(out_dir="X:/out", mode="audio", date_in_name=True, title="My cut"), upload_date="20250101")
    assert au == "2025-01-01 - My cut [abc123].mp4", au


def tidy(folder, base, info, audio=False, subs=()):
    """Run the last download step on a file made in `folder`; returns the folder's sorted file names."""
    path = os.path.join(folder, base)
    open(path, "w").close()
    req = {}
    for lang in subs:
        sp = os.path.splitext(path)[0] + f".{lang}.srt"
        open(sp, "w").close()
        req[lang] = {"filepath": sp}
    pp = engine.TidyNamePP(audio=audio)
    _, out = pp.run({"filepath": path, "requested_subtitles": req, **info})
    assert out["filepath"] == pp.final[-1]
    return sorted(os.listdir(folder))


@check
def tidy_names():
    f = tempfile.mkdtemp(dir=TMP)
    assert tidy(f, "T - 1080p [x].mp4", {"id": "x", "height": 1080, "width": 1920}, subs=["en"]) == \
        ["T - 1080p.en.srt", "T - 1080p.mp4"]
    # The same title again (another video, or the same one downloaded twice): never replace a file.
    assert "T - 1080p (2).mp4" in tidy(f, "T - 1080p [y].mp4", {"id": "y", "height": 1080, "width": 1920})
    # Only a subtitle file has the name already: the pair moves on together, and every old file is untouched.
    g = tempfile.mkdtemp(dir=TMP)
    for name in ("S - 720p.en.srt", "S - 720p (2).mp4"):
        with open(os.path.join(g, name), "w") as fh:
            fh.write("mine: " + name)
    got = tidy(g, "S - 720p [z].mp4", {"id": "z", "height": 720, "width": 1280}, subs=["en"])
    assert got == ["S - 720p (2).mp4", "S - 720p (3).en.srt", "S - 720p (3).mp4", "S - 720p.en.srt"], got
    for name in ("S - 720p.en.srt", "S - 720p (2).mp4"):
        with open(os.path.join(g, name)) as fh:
            assert fh.read() == "mine: " + name, f"{name} was replaced"
    # An upright TikTok is named by its short side.
    assert "Dance - 1080p.mp4" in tidy(f, "Dance - 1920p [7312].mp4", {"id": "7312", "height": 1920, "width": 1080})
    assert "Song.mp3" in tidy(f, "Song [x].mp3", {"id": "x"}, audio=True)
    # A name without our " [ID]" is left alone.
    assert "Other.mp4" in tidy(f, "Other.mp4", {"id": "q", "height": 720})


@check
def tiktok_links():
    video = ("https://www.tiktok.com/@some.one/video/7312345678901234567?is_from_webapp=1",
             "https://vm.tiktok.com/ZMabc123/", "https://www.tiktok.com/t/ZTabc/", "https://m.tiktok.com/v/7312.html")
    for u in video:
        assert engine.tiktok_link_problem(u) is None, u
        assert engine.is_supported(u) and engine.site_name(u) == "TikTok", u
    for u in ("https://www.tiktok.com/@some.one", "https://www.tiktok.com/@some.one?lang=en",
              "https://www.tiktok.com/tag/cats", "https://www.tiktok.com/music/song-7312",
              "https://www.tiktok.com/@a/collection/best-7312"):
        assert engine.tiktok_link_problem(u) == engine.MANY_VIDEOS, u
    assert engine.tiktok_link_problem("https://www.tiktok.com/@a/photo/7312") == engine.TIKTOK_PHOTO
    assert engine.tiktok_link_problem("https://www.youtube.com/@channel") is None
    assert engine.extract_url("look: tiktok.com/@a/video/1 !") == "https://tiktok.com/@a/video/1"
    assert engine.site_name("https://youtu.be/x") == "YouTube"


@check
def tiktok_formats():
    def f(fid, vcodec, note="Direct video", w=1080, h=1920, tbr=2000):
        return {"format_id": fid, "vcodec": vcodec, "acodec": "aac", "ext": "mp4", "width": w, "height": h,
                "tbr": tbr, "format_note": note}
    info = {"duration": 30, "formats": [
        f("h264_1080", "h264"), f("h265_1080", "h265", tbr=1500), f("h264_540", "h264", w=576, h=1024, tbr=800),
        f("download_addr-0", "h264", note="Download video, watermarked", tbr=3000),
        f("bytevc2_1080", "bytevc2", note="(UNPLAYABLE)", tbr=900)]}
    vs = engine.analyze_formats(info)["versions"]
    got = [(v["height"], v["family"], v["vid"]) for v in vs]
    assert got == [(1080, "H.265", "h265_1080"), (1080, "H.264", "h264_1080"), (576, "H.264", "h264_540")], got
    assert all(v["aid"] is None for v in vs), "TikTok streams carry their own sound"
    assert next(v for v in vs if v["family"] == "H.264")["merge"] == "mp4"
    assert engine.describe_streams([info["formats"][0]]) == "1080p H.264"


@check
def upright_picture():
    import io

    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (540, 960), "#ff0000").save(buf, "PNG")
    im = engine.prepare_thumbnail(buf.getvalue(), size=(192, 108))
    assert im.size == (384, 216), im.size
    assert im.getpixel((192, 108))[0] > 200, "the picture itself sits in the middle, whole"
    assert im.getpixel((5, 108))[0] < 160, "the sides are the dimmed copy"


@check
def errors():
    hint = "Sign in through your browser"  # the Settings menu entry the message points to
    with open(os.path.join(os.path.dirname(engine.__file__), "app.py"), encoding="utf-8") as fh:
        assert f'("#", "{hint}")' in fh.read(), "the Settings menu must have the heading the errors name"
    region = engine.friendly_error(Exception("ERROR: This content is restricted in your country (message)"))
    assert hint not in region, region
    age = engine.friendly_error(Exception("ERROR: [youtube] x: Sign in to confirm your age. This video may be..."))
    assert hint in age
    age2 = engine.friendly_error(Exception("ERROR: This video is age-restricted"))
    assert hint in age2
    tt = engine.friendly_error(Exception("ERROR: [TikTok] 7312: Your IP address is blocked from accessing this post"))
    assert "TikTok" in tt and "ERROR" not in tt, tt


# --------------------------------------------------------------------------- #
# run_job against a stand-in for yt-dlp, to check how results are reported
# --------------------------------------------------------------------------- #
class FakeYDL:
    script = None  # function(params) -> info

    def __init__(self, params):
        self.params = params

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def add_post_processor(self, pp, when="post_process"):
        pass

    def extract_info(self, url, download=True):
        return FakeYDL.script(self.params)


def run_fake(script, **opt) -> list[dict]:
    events: list[dict] = []
    real = engine.yt_dlp.YoutubeDL
    FakeYDL.script = script
    engine.yt_dlp.YoutubeDL = FakeYDL
    try:
        out = tempfile.mkdtemp(dir=TMP)
        job = Job(1, "https://youtu.be/x", Options(out_dir=out, **opt), cancel=threading.Event())
        engine.run_job(job, lambda **k: events.append(k))
    finally:
        engine.yt_dlp.YoutubeDL = real
    return events


def video(**kw):
    i = {"_type": "video", "id": "x", "title": "T", "requested_downloads": [
        {"filepath": "", "requested_formats": [{"vcodec": "avc1.640028", "height": 1080, "fps": 30},
                                               {"acodec": "mp4a.40.2", "abr": 128}]}]}
    i.update(kw)
    return i


@check
def result_single_ok():
    last = run_fake(lambda p: video())[-1]
    assert last["status"] == "done" and last["detail"].startswith("Done · 1080p H.264"), last


@check
def result_single_error():
    def s(p):
        p["logger"].error("ERROR: [youtube] x: Private video. Sign in if you've been granted access")
        return None
    last = run_fake(s)[-1]
    assert last["status"] == "error" and "Private video" in last["detail"], last


@check
def result_error_with_info():
    """yt-dlp hands back the video's details even when a later step failed (a merge, a full disk)."""
    def s(p):
        p["logger"].error("ERROR: Postprocessing: Conversion failed!")
        return video()
    last = run_fake(s)[-1]
    assert last["status"] == "error" and "Conversion failed" in last["detail"], last


@check
def result_converting_finished_source():
    """Paused just after the sound arrived, then resumed: nothing is downloaded, but the conversion is still
    reported, or Cancel would leave its half-made file."""
    def s(p):
        for h in p["progress_hooks"]:
            h({"status": "finished", "info_dict": {}, "filename": "X:/out/T [x].webm"})
        for h in p["postprocessor_hooks"]:
            h({"status": "started", "postprocessor": "ExtractAudio", "info_dict": {}})
        return video()
    ev = run_fake(s, mode="audio", resumed=True)
    assert any(e.get("stage") == "ExtractAudio" for e in ev), ev


@check
def result_already_there():
    def s(p):
        p["logger"].debug("[download] X:/out/T - 1080p [x].mp4 has already been downloaded")
        return video()
    last = run_fake(s)[-1]
    assert last["status"] == "done" and last["detail"].startswith("Already in folder"), last


@check
def result_list_not_asked_for():
    # A short link that turns out to be a whole profile, added before its lookup finished: nothing is
    # downloaded (the list is only listed) and the row says why.
    def s(p):
        assert p.get("extract_flat") == "in_playlist", p.get("extract_flat")
        return {"_type": "playlist", "entries": [{"_type": "url", "url": "u1"}, {"_type": "url", "url": "u2"}]}
    last = run_fake(s)[-1]
    assert last["status"] == "error" and last["detail"] == engine.MANY_VIDEOS, last


@check
def result_subtitles_failed():
    def s(p):
        p["logger"].warning("Unable to download video subtitles for 'ar': HTTP Error 429: Too Many Requests")
        return video()
    last = run_fake(s, subtitles=True)[-1]
    assert last["status"] == "done" and last["detail"].endswith("subtitles unavailable"), last


@check
def result_playlist_partial():
    def s(p):
        p["logger"].error("ERROR: [youtube] y: Video unavailable")
        return {"_type": "playlist", "entries": [video(), None, video()]}
    last = run_fake(s, playlist=True)[-1]
    assert last["status"] == "done" and "2 of 3 videos · 1 unavailable" in last["detail"], last


@check
def result_playlist_all_failed():
    def s(p):
        p["logger"].error("ERROR: [youtube] y: Video unavailable")
        return {"_type": "playlist", "entries": [None, None]}
    last = run_fake(s, playlist=True)[-1]
    assert last["status"] == "error", last


@check
def result_cancelled():
    def s(p):
        for h in p["progress_hooks"]:
            h({"status": "downloading", "info_dict": {}, "downloaded_bytes": 1, "total_bytes": 10})
        return video()
    events: list[dict] = []
    real = engine.yt_dlp.YoutubeDL
    FakeYDL.script = s
    engine.yt_dlp.YoutubeDL = FakeYDL
    try:
        job = Job(1, "https://youtu.be/x", Options(out_dir=tempfile.mkdtemp(dir=TMP)), cancel=threading.Event())
        job.cancel.set()
        engine.run_job(job, lambda **k: events.append(k))
    finally:
        engine.yt_dlp.YoutubeDL = real
    assert events[-1]["status"] == "cancelled", events[-1]


# --------------------------------------------------------------------------- #
# Clean-up of unfinished files
# --------------------------------------------------------------------------- #
def touch(*paths):
    for p in paths:
        with open(p, "wb") as f:
            f.write(b"x")


@check
def cleanup_merge():
    d = tempfile.mkdtemp(dir=TMP)
    base = os.path.join(d, "Clip [x] - 1080p [abc]")
    finished = os.path.join(d, "Other video - 720p [zzz].mp4")
    same_video_done = os.path.join(d, "Clip [x] - 720p [abc].mp4")
    touch(base + ".f137.mp4", base + ".f140.m4a.part", base + ".f140.m4a.ytdl", base + ".temp.mp4",
          base + ".f137.mp4.part-Frag3", finished, same_video_done)
    removed = engine.cleanup_partials([base + ".f137.mp4", base + ".f140.m4a"])
    assert sorted(os.listdir(d)) == sorted([os.path.basename(finished), os.path.basename(same_video_done)]), \
        (os.listdir(d), removed)


@check
def cleanup_audio():
    d = tempfile.mkdtemp(dir=TMP)
    src = os.path.join(d, "Song [abc].webm")
    touch(src, os.path.join(d, "Song [abc].mp3"), os.path.join(d, "Song [abc] - 1080p [abc].mp4"))
    engine.cleanup_partials([src], audio_format="mp3", converting=False)
    assert len(os.listdir(d)) == 3, "not converting yet: nothing finished-looking may go"
    engine.cleanup_partials([src], audio_format="mp3", converting=True)
    assert os.listdir(d) == ["Song [abc] - 1080p [abc].mp4"], os.listdir(d)


@check
def cleanup_file_still_open():
    """A stopped ffmpeg lets go of its files a moment after Cancel: they must still be removed."""
    d = tempfile.mkdtemp(dir=TMP)
    src = os.path.join(d, "Song [abc].webm")
    touch(src)
    held = open(os.path.join(d, "Song [abc].mp3"), "wb")
    threading.Timer(0.7, held.close).start()
    engine.cleanup_partials([src], audio_format="mp3", converting=True)
    assert os.listdir(d) == [], os.listdir(d)


# --------------------------------------------------------------------------- #
# The download helper process, against a local web server (no internet)
# --------------------------------------------------------------------------- #
_SERVER = {}


def local_server():
    """Serves generated test clips from 127.0.0.1. Paths under /slow/ trickle out slowly."""
    if _SERVER:
        return _SERVER
    import http.server
    import subprocess

    root = tempfile.mkdtemp(dir=TMP)
    ff = engine.find_ffmpeg()
    nw = {"creationflags": engine.NO_WINDOW, "capture_output": True, "check": True}
    subprocess.run([ff, "-y", "-f", "lavfi", "-i", "testsrc=duration=3:size=320x240:rate=25", "-f", "lavfi",
                    "-i", "sine=duration=3", "-c:v", "libx264", "-c:a", "aac", "-shortest",
                    os.path.join(root, "clip.mp4")], **nw)
    subprocess.run([ff, "-y", "-f", "lavfi", "-i", "color=black:size=64x64:rate=1:duration=1200", "-f", "lavfi",
                    "-i", "sine=duration=1200", "-c:v", "libx264", "-c:a", "aac", "-b:a", "96k", "-shortest",
                    os.path.join(root, "long.mp4")], **nw)

    class H(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **k):
            super().__init__(*a, directory=root, **k)

        def log_message(self, *a):
            pass

        def copyfile(self, src, dst):
            if "/slow/" not in self.path:
                return super().copyfile(src, dst)
            while chunk := src.read(16384):
                dst.write(chunk)
                time.sleep(0.05)

        def translate_path(self, path):
            return super().translate_path(path.replace("/slow/", "/"))

        def do_GET(self):  # with "Range: bytes=N-", so a paused download can continue (Resume)
            rng = self.headers.get("Range", "")
            if not rng.startswith("bytes="):
                return super().do_GET()
            start = int(rng[6:].split("-")[0] or 0)
            _SERVER.setdefault("ranges", []).append(start)
            path = self.translate_path(self.path)
            size = os.path.getsize(path)
            self.send_response(206)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Range", f"bytes {start}-{size - 1}/{size}")
            self.send_header("Content-Length", str(size - start))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start)
                try:
                    self.copyfile(f, self.wfile)
                except OSError:
                    pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    srv.handle_error = lambda *a: None  # a client killed on purpose (Cancel tests) is expected
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _SERVER.update(url=f"http://127.0.0.1:{srv.server_address[1]}", root=root)
    return _SERVER


def run_helper(url, opts, stop_when=None, pythonw=False, pause=False):
    """Run one JobProcess; stop_when(event, proc) -> True stops it. Returns (events, JobProcess)."""
    events: list[dict] = []
    job = Job(1, url, opts, cancel=threading.Event())
    proc = engine.JobProcess(job)
    real = engine.child_cmd
    if pythonw:
        exe = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
        engine.child_cmd = lambda: [exe, os.path.join(engine.app_dir(), "app.py")]

    def emit(**k):
        events.append(k)
        if stop_when and stop_when(k, proc):
            threading.Thread(target=lambda: proc.stop(pause=pause), daemon=True).start()
    try:
        t = threading.Thread(target=proc.run, args=(emit,))
        t.start()
        t.join(180)
        assert not t.is_alive(), "helper did not finish"
    finally:
        engine.child_cmd = real
    return events, proc


@check
def helper_download():
    s = local_server()
    for pyw in (False, True):
        out = tempfile.mkdtemp(dir=TMP)
        ev, _ = run_helper(s["url"] + "/clip.mp4", Options(out_dir=out), pythonw=pyw)
        assert ev[-1]["status"] == "done", (pyw, ev[-1])
        assert any(e.get("status") == "downloading" for e in ev), "progress should arrive"
        files = os.listdir(out)
        assert len(files) == 1 and files[0].endswith(".mp4"), files
        assert files[0] == "clip.mp4", f"the finished file keeps no video ID: {files}"
        assert ev[-1]["filepath"] == os.path.join(out, files[0]), f"Done points to another file: {ev[-1]}"


@check
def helper_cancel_download():
    s = local_server()
    out = tempfile.mkdtemp(dir=TMP)
    ev, proc = run_helper(s["url"] + "/slow/long.mp4", Options(out_dir=out),
                          stop_when=lambda e, p: e.get("status") == "downloading")
    assert ev[-1]["status"] == "cancelled", ev[-1]
    assert os.listdir(out) == [], f"unfinished files left: {os.listdir(out)}"


@check
def helper_pause_resume():
    """Pause keeps the unfinished file; Resume asks the server for the rest and finishes as Done."""
    s = local_server()
    out = tempfile.mkdtemp(dir=TMP)
    ev, proc = run_helper(s["url"] + "/slow/long.mp4", Options(out_dir=out), pause=True,
                          stop_when=lambda e, p: e.get("status") == "downloading" and e.get("progress", 0) > 0.05)
    assert ev[-1]["status"] == "paused", ev[-1]
    left = os.listdir(out)
    assert any(f.endswith(".part") for f in left), f"Pause should keep the .part file: {left}"
    s.pop("ranges", None)
    ev, proc = run_helper(s["url"] + "/long.mp4", Options(out_dir=out, resumed=True))
    assert ev[-1]["status"] == "done" and ev[-1]["detail"].startswith("Done"), ev[-1]
    assert s.get("ranges") and s["ranges"][0] > 0, f"Resume started from the beginning: {s.get('ranges')}"
    files = os.listdir(out)
    assert len(files) == 1 and files[0].endswith(".mp4"), files


@check
def helper_cancel_conversion():
    s = local_server()
    out = tempfile.mkdtemp(dir=TMP)
    seen = {}

    def stop_when(e, p):
        if e.get("detail") == "Converting audio…" and not seen:
            seen["t"] = time.monotonic()
            end = time.monotonic() + 10  # let ffmpeg start writing the mp3
            while time.monotonic() < end and not any(f.endswith(".mp3") for f in os.listdir(out)):
                time.sleep(0.05)
            seen["procs"] = procs.tree(p.proc.pid)
            return True
        return False
    ev, proc = run_helper(s["url"] + "/long.mp4", Options(out_dir=out, mode="audio", audio_format="mp3"),
                          stop_when=stop_when)
    assert seen, f"never reached the conversion: {ev[-1]}"
    assert ev[-1]["status"] == "cancelled", ev[-1]
    assert any("ffmpeg" in exe for exe in seen["procs"].values()), f"no ffmpeg to stop: {seen['procs']}"
    left = procs.still_running(seen["procs"])
    assert not left, f"kept running after Cancel: {left}"
    assert os.listdir(out) == [], f"files left after cancelling the conversion: {os.listdir(out)}"


@check
def helper_cancel_late_step():
    """Cancel ends ffmpeg first; the helper may still report its next step before it ends too."""
    import json

    out = tempfile.mkdtemp(dir=TMP)
    src = os.path.join(out, "Song [abc].webm")
    touch(src, os.path.join(out, "Song [abc].mp3"))
    lines = [json.dumps(x) for x in ({"file": src, "status": "downloading"},
                                     {"status": "processing", "stage": "ExtractAudio"},
                                     {"status": "processing", "stage": "Metadata", "detail": "late"})]
    code = f"import time\nfor x in {lines!r}: print(x, flush=True)\ntime.sleep(60)"
    real = engine.child_cmd
    engine.child_cmd = lambda: [sys.executable, "-c", code]
    try:
        proc = engine.JobProcess(Job(1, "https://youtu.be/x", Options(out_dir=out, mode="audio", audio_format="mp3"),
                                     cancel=threading.Event()))
        ev: list[dict] = []

        def emit(**k):
            ev.append(k)
            if k.get("detail") == "late":
                threading.Thread(target=proc.stop, daemon=True).start()
        proc.run(emit)
    finally:
        engine.child_cmd = real
    assert ev[-1]["status"] == "cancelled" and os.listdir(out) == [], (ev[-1], os.listdir(out))


# --------------------------------------------------------------------------- #
# The app itself: What's new, first-run screen, engine update check (appinfo.py)
# --------------------------------------------------------------------------- #
@check
def whats_new_from_changelog():
    import re

    import appinfo

    root = os.path.dirname(os.path.abspath(engine.__file__))
    with open(os.path.join(root, "app.py"), encoding="utf-8") as f:  # not imported: that would start a log
        version = re.search(r'^APP_VERSION = "(.+?)"', f.read(), re.M).group(1)
    items = appinfo.whats_new(appinfo.read_changelog(root), version)
    assert items, f"CHANGELOG.md has no section for {version}: What's new would be empty"
    assert len(items) <= 5, "What's new shows at most 5 items"
    named = [n for n, t in items if n]
    assert named and all(t for _n, t in items), items
    sample = "## 2.0.0 (2027-01-01)\n- **Big thing:** does it.\n- General improvements.\n## 1.9.0\n- **Old:** x\n"
    assert appinfo.whats_new(sample, "2.0.0") == [("Big thing", "does it."), ("", "General improvements.")]
    assert appinfo.whats_new(sample, "3.0.0") == []


@check
def engine_versions():
    import appinfo

    assert appinfo.is_newer("2026.11.30", "2026.10.26")
    assert not appinfo.is_newer("2026.1.5", "2026.01.05"), "PyPI drops leading zeros: same version"
    assert appinfo.is_newer("2026.10.26.1", "2026.10.26")
    assert not appinfo.is_newer("", "2026.10.26")


@check
def first_run_screen():
    import appinfo

    s = appinfo.startup_screen
    assert s({}, False, "1.5.0") == "tour", "fresh install: the tour"
    assert s({"tour_seen": True, "last_version_seen": "1.5.0"}, True, "1.5.0") is None
    assert s({"version": 1, "mode": "Video"}, True, "1.5.0") == "whats_new", "settings from 1.4.0: What's new"
    assert s({"tour_seen": True, "last_version_seen": "1.5.0"}, True, "1.6.0") == "whats_new"
    assert s({"tour_seen": True, "last_version_seen": "1.6.0"}, True, "1.5.0") is None, "older build: nothing"


@check
def app_release():
    """The newest release as GitHub describes it: version, installer link, What's new items."""
    import pathlib

    import appinfo

    repo = "alistotleLB/YT-Downloader"
    setup = f"https://github.com/{repo}/releases/download/v1.6.0/YT-Downloader-Setup.exe"
    body = ("# YT Downloader 1.6.0\n\nIntro.\n\n## Download\n\n- not this\n\n## What's new\n\n"
            "- **Installer:** install it like any app.\n- **Updates itself:** in the background.\n\n"
            "## Known issues\n\n- not this either\n")
    data = {"tag_name": "v1.6.0", "html_url": f"https://github.com/{repo}/releases/tag/v1.6.0", "body": body,
            "assets": [{"name": "YT-Downloader-Windows.zip", "browser_download_url": setup[:-21] + "Windows.zip"},
                       {"name": "YT-Downloader-Setup.exe", "browser_download_url": setup}]}
    r = appinfo.parse_release(data, repo)
    assert r["version"] == "1.6.0" and r["setup_url"] == setup, r
    assert r["notes"] == [("Installer", "install it like any app."), ("Updates itself", "in the background.")], r
    data["assets"][1]["browser_download_url"] = "https://example.com/YT-Downloader-Setup.exe"
    assert appinfo.parse_release(data, repo)["setup_url"] is None, "an installer from anywhere else is ignored"
    data["assets"] = []
    assert appinfo.parse_release(dict(data, body=""), repo)["notes"] == []
    # Installed copies are recognised by the uninstaller the installer writes next to the exe.
    d = tempfile.mkdtemp(dir=TMP)
    assert not appinfo.is_installed(d)
    open(os.path.join(d, appinfo.UNINSTALLER), "wb").close()
    assert appinfo.is_installed(d)
    # Downloading: a whole installer is kept; a file that isn't one is refused and nothing is left behind.
    good = os.path.join(d, "good.exe")
    with open(good, "wb") as f:
        f.write(b"MZ" + b"\0" * 1_200_000)
    seen = []
    out = appinfo.download_file(pathlib.Path(good).as_uri(), os.path.join(d, "got.exe"), seen.append)
    assert os.path.getsize(out) == 1_200_002 and seen and seen[-1] == 1.0, seen[-3:]
    bad = os.path.join(d, "bad.html")
    with open(bad, "wb") as f:
        f.write(b"<html>" + b"x" * 1_200_000)
    try:
        appinfo.download_file(pathlib.Path(bad).as_uri(), os.path.join(d, "bad.exe"))
        raise AssertionError("a non-installer was accepted")
    except OSError:
        pass
    assert not os.path.exists(os.path.join(d, "bad.exe")) and not os.path.exists(os.path.join(d, "bad.exe.part"))


# --------------------------------------------------------------------------- #
# Real downloads (opt-in): a 19-second public clip, small qualities
# --------------------------------------------------------------------------- #
LIVE_URL = "https://www.youtube.com/watch?v=jNQXAC9IVRw"


def live():
    out = tempfile.mkdtemp(dir=TMP)
    info = engine.fetch_info(LIVE_URL)
    vs = [v for v in info["analysis"]["versions"] if v["height"] <= 360]
    assert len({v["height"] for v in vs}) >= 2, f"need two small qualities, got {[v['label'] for v in vs]}"
    picks = []
    for h in sorted({v["height"] for v in vs})[-2:]:
        v = next(x for x in vs if x["height"] == h)
        picks.append(v)

    def run(v, **extra):
        ev: list[dict] = []
        o = Options(out_dir=out, format_id=engine.format_selector(v), merge=v.get("merge"),
                    height=v["height"], family=v["family"], **extra)
        engine.run_job(Job(1, LIVE_URL, o, cancel=threading.Event()), lambda **k: ev.append(k))
        print("   ", v["label"], "->", ev[-1]["status"], "|", ev[-1]["detail"])
        return ev[-1]

    a, b = run(picks[0]), run(picks[1])
    assert a["status"] == b["status"] == "done", (a, b)
    files = sorted(os.listdir(out))
    print("    files:", files)
    assert len([f for f in files if not f.endswith(".srt")]) == 2, "two qualities should give two files"
    again = run(picks[1])
    assert again["status"] == "done", again
    files = sorted(os.listdir(out))
    assert not any("[" in f for f in files), f"no video ID in the names: {files}"
    assert any(" (2)." in f for f in files), f"the same version twice must not replace the first: {files}"
    # The full real path: helper process (--job), YouTube, subtitles, in a fresh folder.
    out2 = tempfile.mkdtemp(dir=TMP)
    v = picks[0]
    o = Options(out_dir=out2, format_id=engine.format_selector(v), merge=v.get("merge"), height=v["height"],
                family=v["family"], subtitles=True)
    ev, _ = run_helper(LIVE_URL, o)
    print("    helper + subtitles ->", ev[-1]["status"], "|", ev[-1]["detail"], "|", sorted(os.listdir(out2)))
    assert ev[-1]["status"] == "done", ev[-1]


def live_tiktok():
    """A real TikTok: looked up and downloaded through the helper. The address comes from yt-dlp's own tests,
    the first one still online."""
    from yt_dlp.extractor.tiktok import TikTokIE
    urls = [t["url"] for t in TikTokIE._TESTS if "/video/" in t.get("url", "")]
    info, url, tried = None, None, []
    for url in urls[:8]:
        try:
            info = engine.fetch_info(url)
            if info["analysis"] and info["analysis"]["versions"]:
                break
        except Exception as e:  # noqa: BLE001
            tried.append(f"{url}: {engine.friendly_error(e)}")
        info = None
    assert info, "no TikTok test video could be looked up:\n  " + "\n  ".join(tried)
    vs = info["analysis"]["versions"]
    print("    TikTok:", url, "|", info["title"][:50], "|", [v["label"] for v in vs])
    assert info["thumbnail"], "a preview picture"
    pic = engine.prepare_thumbnail(engine.fetch_thumbnail(info["thumbnail"]), size=(384, 216))
    assert pic.size == (768, 432), pic.size
    h264 = [v for v in vs if v["family"] == "H.264"]
    assert h264, "TikTok should offer H.264"
    v = h264[-1]  # the smallest H.264 version
    out = tempfile.mkdtemp(dir=TMP)
    o = Options(out_dir=out, format_id=engine.format_selector(v), merge=v.get("merge"), height=v["height"],
                family=v["family"], date_in_name=True)
    ev, _ = run_helper(url, o)
    files = sorted(os.listdir(out))
    print("    ->", ev[-1]["status"], "|", ev[-1]["detail"], "|", files)
    assert ev[-1]["status"] == "done", ev[-1]
    assert len(files) == 1 and files[0].endswith(f" - {v['height']}p.mp4") and "[" not in files[0], files
    import re
    assert re.match(r"\d{4}-\d{2}-\d{2} - ", files[0]), files


def main(argv):
    only = argv[argv.index("--only") + 1] if "--only" in argv else None
    names_ = [only] if only else list(CHECKS)
    failed = 0
    for n in names_:
        try:
            CHECKS[n]()
            print(f"PASS  {n}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {n}: {type(e).__name__}: {e}")
    lives = [live, live_tiktok] if "--live" in argv else []
    for fn in lives:
        try:
            fn()
            print(f"PASS  {fn.__name__}")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL  {fn.__name__}: {type(e).__name__}: {e}")
    print(f"\n{len(names_) + len(lives) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
