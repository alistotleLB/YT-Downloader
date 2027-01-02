"""Checks for engine.py. No window opens.

    .venv\\Scripts\\python.exe tests\\check_engine.py              all offline checks (no internet)
    .venv\\Scripts\\python.exe tests\\check_engine.py --only names one check (or a,b,c)
    .venv\\Scripts\\python.exe tests\\check_engine.py --live       also real downloads from YouTube and TikTok (needs internet)
    --limit <seconds>                                          how long one check may take (usually 240)

The checks run one after the other in a second process, which reports every start and every end. So a check that ends
that process, hangs, or breaks in a thread counts as failed, and the ones after it still run.
"""
from __future__ import annotations

import atexit
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import procs  # noqa: E402
import runner  # noqa: E402
import yt_dlp  # noqa: E402

import engine  # noqa: E402
from engine import Job, Options  # noqa: E402

CHECKS = {}
if sys.argv[1:2] == ["--inside"]:  # the folder of the process that watches this one, which removes it
    TMP = sys.argv[4]
else:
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
        engine.literal_names(y)
        return os.path.basename(y.prepare_filename(base)) if not opts.playlist else \
            os.path.relpath(y.prepare_filename(base), opts.out_dir)


@check
def runs_on_python_3_11():
    """run.bat accepts Python 3.11, which is stricter about what may stand between the braces of an f-string: no
    backslash, no comment, no quotes of the same kind."""
    import ast
    import io
    import tokenize
    root = os.path.dirname(os.path.abspath(engine.__file__))

    def wrong(src):
        ast.parse(src, feature_version=(3, 11))
        around, found = [], []
        for t in tokenize.generate_tokens(io.StringIO(src).readline):
            kind = tokenize.tok_name[t.type]
            if kind == "FSTRING_START":
                q = t.string.lstrip("rRfF")
                if around and q[0] == around[-1][0]:
                    found.append(t.start)
                around.append(q)
            elif kind == "FSTRING_END":
                around.pop()
            elif around and (kind == "COMMENT" or kind == "NL" and len(around[-1]) == 1 or kind == "STRING" and (
                    "\\" in t.string or t.string.lstrip("rRbBuU")[0] == around[-1][0])):
                found.append(t.start)
        return found
    assert wrong('f"{a or r\'[^x]\\d\'}"') and wrong('f"{a["b"]}"') and not wrong('f"{a[\'b\']}\\n"')
    for name in os.listdir(root):
        if name.endswith(".py"):
            with open(os.path.join(root, name), encoding="utf-8") as f:
                assert not wrong(f.read()), (name, wrong(open(os.path.join(root, name), encoding="utf-8").read()))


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


TAG = "p0123456789ab"


@check
def names_with_code():
    """The download's own code is in every name on the way, also for parts, and only a real code counts."""
    a = file_name(Options(out_dir="X:/out", tag=TAG))
    assert a == f"Same title - 1080p [abc123 {TAG}].mp4", a
    assert file_name(Options(out_dir="X:/out", tag=TAG, mode="audio"), ext="mp3") == f"Same title [abc123 {TAG}].mp3"
    p = file_name(Options(out_dir="X:/out", tag=TAG, parts=[[2, 4]]))
    assert p == f"Same title - 0m02s to 0m04s - 1080p [abc123 {TAG}].mp4", p
    assert file_name(Options(out_dir="X:/out", tag="..")) == "Same title - 1080p [abc123].mp4"
    assert engine.job_tag(Options(tag=engine.new_tag())) and engine.new_tag() != engine.new_tag()


@check
def names_literal():
    """The folder and the user's title are taken as they are, whatever they contain."""
    os.environ["YTDLCHECK"] = "REPLACED"
    folder, title = "X:/50% off %YTDLCHECK% $YTDLCHECK ~ %(title)s $$YTDLCHECK", "$YTDLCHECK 100% %YTDLCHECK% ${YTDLCHECK} %(id)s"
    for o in (Options(out_dir=folder, title=title, date_in_name=True), Options(out_dir=folder, title=title, tag=TAG),
              Options(out_dir=folder, title=title, parts=[[1, 3]], tag=TAG, mode="audio"), Options(out_dir="~")):
        ydl = engine.build_ydl_opts(o)
        with yt_dlp.YoutubeDL({"outtmpl": ydl["outtmpl"], "quiet": True, "windowsfilenames": True}) as y:
            engine.literal_names(y)
            got = y.prepare_filename({"id": "abc", "title": "T $YTDLCHECK", "ext": "mp4", "upload_date": "20261203"})
        assert got.startswith(o.out_dir.replace("/", os.sep) + os.sep) and "REPLACED" not in got, got
        assert not o.title or title in os.path.basename(got), got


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


def tidy(folder, base, info, audio=False, subs=(), tag=""):
    """Run the last download step on a file made in `folder`; returns the folder's sorted file names."""
    path = os.path.join(folder, base)
    with open(path, "w") as fh:
        fh.write("x")
    req = {}
    for lang in subs:
        sp = os.path.splitext(path)[0] + f".{lang}.srt"
        open(sp, "w").close()
        req[lang] = {"filepath": sp}
    pp = engine.TidyNamePP(audio=audio, tag=tag)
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
def tidy_names_with_code():
    f = tempfile.mkdtemp(dir=TMP)
    size = {"height": 1080, "width": 1920}
    assert tidy(f, f"T [live] - 1080p [x {TAG}].mp4", {"id": "x", **size}, subs=["en"], tag=TAG) == \
        ["T [live] - 1080p.en.srt", "T [live] - 1080p.mp4"]
    assert f"T [live] - 1080p (2).mp4" in tidy(f, f"T [live] - 1080p [x {TAG}].mp4", {"id": "x", **size}, tag=TAG)
    assert "Dance - 1080p.mp4" in tidy(f, f"Dance - 1920p [7 {TAG}].mp4", {"id": "7", "height": 1920, "width": 1080},
                                       tag=TAG)
    # A file of an older version, without a code, still gets its tidy name.
    assert "Old.mp4" in tidy(f, "Old [x].mp4", {"id": "x"})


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
def link_problems():
    """Links to many videos are turned away before anything is looked up; every kind of link to one video passes."""
    vid = "jNQXAC9IVRw"
    for u in (f"https://www.youtube.com/watch?v={vid}", f"https://youtu.be/{vid}?t=3", f"https://m.youtube.com/shorts/{vid}",
              f"https://www.youtube.com/live/{vid}?si=x", f"https://www.youtube.com/embed/{vid}",
              f"https://www.youtube.com/watch?v={vid}&list=PL1", f"https://youtu.be/{vid}?list=PL1",
              "https://www.youtube.com/@name/live", "https://www.youtube.com/clip/Ugkx", "https://example.com/@name",
              "https://vm.tiktok.com/ZMabc123/", f"https://www.youtube.com/attribution_link?u=/watch"):
        assert engine.link_problem(u) is None, (u, engine.link_problem(u))
    lists = ["https://www.youtube.com/" + x for x in (
        "@name", "@name/videos", "@name/shorts?view=0", "channel/UCabc", "channel/UCabc/streams", "c/Name", "user/name",
        "SomeName", "results?search_query=cats", "hashtag/cats", "feed/subscriptions", "", "playlist?list=PL1")]
    for u in (*lists, "https://www.tiktok.com/@some.one"):
        assert engine.link_problem(u) == engine.MANY_VIDEOS, u
    assert engine.link_problem("https://www.tiktok.com/@a/photo/7312") == engine.TIKTOK_PHOTO
    assert engine.link_problem("https://www.youtube.com/playlist?list=PL1", playlists=True) is None
    for call in (lambda: engine.fetch_info("https://www.youtube.com/@name"),):  # never goes online for it
        try:
            call()
            raise AssertionError("looked up")
        except engine.DownloadError as e:
            assert engine.friendly_error(e) == engine.MANY_VIDEOS, e
    ev = []
    engine.run_job(Job(1, "https://www.youtube.com/@name", Options(out_dir=tempfile.mkdtemp(dir=TMP))),
                   lambda **k: ev.append(k))
    assert ev[-1]["status"] == "error" and ev[-1]["detail"] == engine.MANY_VIDEOS, ev


@check
def link_identity():
    vid, f = "jNQXAC9IVRw", engine.same_video
    for u in (f"https://www.youtube.com/watch?v={vid}", f"http://youtu.be/{vid}?si=abc", f"youtube.com/shorts/{vid}",
              f"https://music.youtube.com/watch?list=PL1&v={vid}&t=4s", f"https://www.youtube-nocookie.com/embed/{vid}",
              f" https://m.youtube.com/live/{vid}/ "):
        assert f(u) == "youtube:" + vid, (u, f(u))
    for u in ("https://www.tiktok.com/@some.one/video/7312345678901234567?is_from_webapp=1",
              "https://m.tiktok.com/v/7312345678901234567.html", "https://www.tiktok.com/embed/v2/7312345678901234567"):
        assert f(u) == "tiktok:7312345678901234567", (u, f(u))
    for u in ("https://vm.tiktok.com/ZMabc123/", "https://example.com/watch?v=jNQXAC9IVRw", "https://youtu.be/short",
              "https://[broken", ""):
        assert f(u) == u, (u, f(u))
    names_ = [engine.site_name(u) for u in ("https://youtu.be/x", "https://vm.tiktok.com/x", "https://www.vimeo.com/1",
                                            "http://127.0.0.1:80/x", "https://[broken", "https://notyoutube.com/x")]
    assert names_ == ["YouTube", "TikTok", "vimeo.com", "127.0.0.1", "the site", "notyoutube.com"], names_


@check
def link_in_long_text():
    """Whatever is on the clipboard: finding a link in it takes no time."""
    for text in ("a" * 100_000, "a." * 50_000, "a-" * 50_000, "youtube.com " * 9_000, "http" * 25_000):
        t0 = time.perf_counter()
        assert engine.extract_url(text) is None, text[:20]
        spent = time.perf_counter() - t0
        assert spent < 0.25, (text[:20], spent)  # (normally a few thousandths; the PC may be busy)
    for text, url in (("see www.youtube.com/watch?v=1.", "https://www.youtube.com/watch?v=1"),
                      ("a" * 90_000 + " m.youtube.com/shorts/1", "https://m.youtube.com/shorts/1"),
                      ("(youtu.be/1)", "https://youtu.be/1"), ("x https://vimeo.com/1, y", "https://vimeo.com/1")):
        assert engine.extract_url(text) == url, engine.extract_url(text)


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


@check
def errors_sign_in():
    """Trouble with the browser's sign-in, in plain words that say what to do."""
    def say(text):
        got = engine.friendly_error(Exception("ERROR: " + text))
        assert "Settings" in got and not any(x in got for x in ("DPAPI", "http", "Errno", "database", "ERROR")), got
        return got
    assert "Firefox" in say("Failed to decrypt with DPAPI. See  https://github.com/yt-dlp/yt-dlp/issues/10927  for more")
    assert "Close it" in say("Could not copy Chrome cookie database. See  https://github.com/yt-dlp/yt-dlp/issues/7271")
    assert "Close it" in say("[Errno 13] Permission denied: 'C:\\Users\\x\\Network\\Cookies'")
    assert "couldn't find" in say('could not find firefox cookies database in "C:\\Users\\x"')
    many = engine.friendly_error(Exception("ERROR: [TikTok] 7: Unable to download: HTTP Error 429: Too Many Requests"))
    assert "too many requests" in many and "429" not in many, many
    # YouTube's own question also names cookies: it keeps its own hint.
    bot = engine.friendly_error(Exception("ERROR: [youtube] x: Sign in to confirm you're not a bot. Your IP is likely "
                                          "being blocked. Use --cookies-from-browser for the authentication"))
    assert engine.SIGN_IN_HINT in bot, bot

    def s(p):  # yt-dlp reports the reason and then raises an error that doesn't name it
        p["logger"].error('ERROR: could not find edge cookies database in "C:\\x"')
        raise yt_dlp.cookies.CookieLoadError("failed to load cookies")
    last = run_fake(s, cookies="edge")[-1]
    assert last["status"] == "error" and "couldn't find" in last["detail"] and last["problems"], last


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


def video(size=10, **kw):
    path = os.path.join(tempfile.mkdtemp(dir=TMP), "T.mp4")
    with open(path, "wb") as f:
        f.write(b"x" * size)
    i = {"_type": "video", "id": "x", "title": "T", "requested_downloads": [
        {"filepath": path, "requested_formats": [{"vcodec": "avc1.640028", "height": 1080, "fps": 30},
                                               {"acodec": "mp4a.40.2", "abr": 128}]}]}
    i.update(kw)
    return i


@check
def result_single_ok():
    last = run_fake(lambda p: video())[-1]
    assert last["status"] == "done" and last["detail"].startswith("Done · 1080p H.264"), last


@check
def result_without_a_file():
    """Done means that there is a file with something in it."""
    gone = video()
    os.remove(gone["requested_downloads"][0]["filepath"])
    for info in (video(size=0), gone):
        last = run_fake(lambda p: info)[-1]
        assert last["status"] == "error" and "without a file" in last["detail"], last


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
    last = run_fake(lambda p: {"_type": "multi_video", "entries": [video()]})[-1]
    assert last["status"] == "error" and last["detail"] == engine.MANY_VIDEOS, last


@check
def result_subtitles_failed():
    def s(p):
        p["logger"].warning("Unable to download video subtitles for 'ar': HTTP Error 429: Too Many Requests")
        return video()
    last = run_fake(s, subtitles=True, sub_langs=["en", "ar"])[-1]
    assert last["status"] == "done" and last["note"] == "Subtitles in Arabic couldn't be downloaded.", last


@check
def result_playlist_partial():
    """Only finished files count: yt-dlp also returns the videos whose download failed."""
    ev, out = playlist_run(gone=2)
    assert ev[-1]["status"] == "done" and "1 of 2 videos · 1 unavailable" in ev[-1]["detail"], ev[-1]
    assert os.path.isfile(ev[-1]["filepath"]) and os.path.basename(ev[-1]["filepath"]) == "001 - V1 - 1080p.mp4", ev[-1]
    ev, _ = playlist_run(gone=(1, 2))
    assert ev[-1]["status"] == "error", ev[-1]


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
    """A download of an older version, without a code: its unfinished files go, whatever looks finished stays."""
    d = tempfile.mkdtemp(dir=TMP)
    base = os.path.join(d, "Clip [x] - 1080p [abc]")
    keep = ["Other video - 720p [zzz].mp4", "Clip [x] - 720p [abc].mp4", "Song [abc].webm", "Song [abc].mp3"]
    touch(base + ".f137.mp4", base + ".f140.m4a.part", base + ".f140.m4a.ytdl", base + ".f137.mp4.part-Frag3",
          os.path.join(d, "Song [abc].webm.part"), *(os.path.join(d, f) for f in keep))
    files = [base + ".f137.mp4", base + ".f140.m4a", *(os.path.join(d, f) for f in keep)]
    engine.JobProcess(Job(1, "https://example.com/v", Options(out_dir=d), files=files)).cleanup()
    assert sorted(os.listdir(d)) == sorted(keep), os.listdir(d)


@check
def cleanup_by_code():
    """Everything a stopped download left has its code; nothing without it is touched, whatever the list says."""
    d = tempfile.mkdtemp(dir=TMP)
    mine = [f"T - 1080p [abc {TAG}]" + e for e in (
        ".f137.mp4", ".f140.m4a.part", ".f140.m4a.part.ytdl", ".temp.mp4", ".en.vtt", ".en.srt", ".ar.vtt.part", ".webm",
        ".mp3", ".f137.mp4.src")]
    keep = ["T - 1080p [abc].mp4", "T [abc].mp3", "T [abc].webm", "T - 1080p.mp4", "T - 1080p [abc pffffffffffff].f137.mp4",
            f"about {TAG}.txt", f"About [abc {TAG}].docx", f"T [abc {TAG}].mp4.zip", f"abc {TAG}].mp4"]
    touch(*(os.path.join(d, x) for x in mine + keep))
    # Never started in this session, and with only half of its files known.
    job = Job(1, "https://youtu.be/x", Options(out_dir=d, mode="audio", tag=TAG),
              files=[os.path.join(d, mine[0]), os.path.join(d, "T [abc].mp3"), 5, "", None])
    proc = engine.JobProcess(job)
    proc.stage = "ExtractAudio"
    proc.cleanup()
    assert sorted(os.listdir(d)) == sorted(keep), os.listdir(d)


@check
def start_afresh():
    """A download saved by 1.9.0 or older begins again under a new code. Its unfinished files go, but nothing that
    looks finished, nothing of another video and nothing that another row names too."""
    d, vid = tempfile.mkdtemp(dir=TMP), "jNQXAC9IVRw"
    mine = [f"V - 1080p [{vid}]" + e for e in (".f137.mp4", ".f140.m4a.part", ".f140.m4a.ytdl", ".f140.m4a.part-Frag3",
                                               ".f140.m4a.part-Frag12.part",
                                               ".en.vtt.part")]
    keep = [f"V [{vid}].mp3", f"V - 1080p [{vid}].mp4", f"V - 1080p [{vid}].en.srt", "V - 1080p [zzzzzzzzzzz].f137.mp4",
            f"Other [{vid}].f137.mp4.part", f"V - 1080p [{vid}].f140.m4a.part-Frag3.bak", f"V - 1080p [{vid}].f140.m4a.part-Frag3.مقابلة",
            f"V - 1080p [{vid}].f140.m4a.part-Fragment.docx", f"Shared [{vid}].f137.mp4", f"Shared [{vid}].f137.mp4.part",
            new := f"New [{vid} {TAG}].f137.mp4"]
    touch(*(os.path.join(d, x) for x in mine + keep))
    shared = os.path.join(d, f"Shared [{vid}].f137.mp4")
    listed = [os.path.join(d, x) for x in (f"V - 1080p [{vid}].f137.mp4", f"V - 1080p [{vid}].f140.m4a",
                                           f"V - 1080p [{vid}].en.vtt", *keep[:4], keep[-1])] + [shared, 7]
    job = Job(1, f"https://youtu.be/{vid}", Options(out_dir=d, resumed=True), files=list(listed))
    engine.start_afresh(job, [shared.upper(), None])
    assert engine.job_tag(job.opts) and job.files == [] and not job.opts.resumed, job
    assert sorted(os.listdir(d)) == sorted(keep), os.listdir(d)
    # Parts of a video had a code in their names already. Two copied rows get one each.
    part = os.path.join(d, f"V - 0m01s to 0m02s [{vid} {TAG}].mp4")
    touch(part, part[:-4] + ".temp.1.mov", part[:-4] + ".en.vtt", part[:-4] + ".temp.mp4", part[:-4] + ".temp.txt")
    others = (".mp4.bak", ".docx", ".temp.bak", ".temp.1.bak", ".temp.1.mov.bak")
    touch(*(part[:-4] + x for x in others))
    keep += [os.path.basename(part)[:-4] + x for x in others]
    two = [Job(n, f"https://youtu.be/{vid}", Options(out_dir=d, parts=[[1, 2]]), files=[part]) for n in (1, 2)]
    engine.start_afresh(two[0], two[1].files)
    assert len(os.listdir(d)) == len(keep) + 5, "the other row names them too"
    engine.start_afresh(two[1], two[0].files)
    assert sorted(os.listdir(d)) == sorted([*keep, os.path.basename(part)]), os.listdir(d)
    assert len({TAG, *(j.opts.tag for j in two)}) == 3, two
    # A copied entry of a new download: the files with that code belong to the first one.
    job = Job(1, f"https://youtu.be/{vid}", Options(out_dir=d, tag=TAG), files=[os.path.join(d, new)])
    engine.start_afresh(job)
    assert job.opts.tag != TAG and job.files == [] and os.path.isfile(os.path.join(d, new))


@check
def cleanup_damaged_list():
    """File names in a damaged list never make the clean-up remove somebody else's files."""
    d, other = tempfile.mkdtemp(dir=TMP), tempfile.mkdtemp(dir=TMP)
    names_ = ["Holiday.f1.mp4", "Holiday.temp.mp4", "Holiday.mp4.part", "Song [zzzzzzzzzzz].mp3", "Song [zzzzzzzzzzz].webm",
              "Other - 720p [zzzzzzzzzzz].f137.mp4", "V - 720p [jNQXAC9IVRw].mp4"]
    touch(*(os.path.join(x, n) for x in (d, other) for n in names_), os.path.join(other, "V [jNQXAC9IVRw].f1.mp4"))
    files = [os.path.join(x, n) for x in (d, other) for n in names_] + [
        os.path.join(d, "..", os.path.basename(other), "V [jNQXAC9IVRw].f1.mp4"), "", 7, None, "V [jNQXAC9IVRw].f1.mp4",
        os.path.join(d, "V - 720p [jNQXAC9IVRw].f137.mp4")]
    before = [sorted(os.listdir(x)) for x in (d, other)]
    for o in (Options(out_dir=d, mode="audio"), Options(out_dir=d), Options(out_dir=d, parts=[[1, 2]]), Options()):
        proc = engine.JobProcess(Job(1, "https://youtu.be/jNQXAC9IVRw", o, files=list(files)))
        proc.stage = "ExtractAudio"  # as a damaged list may say
        proc.cleanup()
        assert [sorted(os.listdir(x)) for x in (d, other)] == before, (o, os.listdir(d), os.listdir(other))
    touch(os.path.join(d, "V - 720p [jNQXAC9IVRw].f137.mp4"))  # its own, from an older version
    engine.JobProcess(Job(1, "https://youtu.be/jNQXAC9IVRw", Options(out_dir=d), files=files)).cleanup()
    assert sorted(os.listdir(d)) == before[0], os.listdir(d)


@check
def cleanup_only_in_its_own_folder():
    """A file with this download's own code in another folder (a copy somebody put there) stays, also when the saved
    list names it."""
    top = tempfile.mkdtemp(dir=TMP)
    out, near, far = (os.path.join(top, n) for n in ("Videos", "Videos 2", "مقابلة 🎬"))
    for d in (out, near, far):
        os.mkdir(d)
    names_ = [f"T [abc {TAG}]{e}" for e in (".mp4", ".f137.mp4.part")]
    touch(*(os.path.join(d, n) for d in (out, near, far) for n in names_), os.path.join(top, names_[0]))
    files = [os.path.join(d, n) for d in (out, near, far) for n in names_] + [
        os.path.join(top, names_[0]), os.path.join(out, "..", "Videos 2", names_[0])]
    engine.JobProcess(Job(1, "https://youtu.be/x", Options(out_dir=out, tag=TAG), files=files)).cleanup()
    assert os.listdir(out) == [], f"its own unfinished files: {os.listdir(out)}"
    assert sorted(os.listdir(near)) == sorted(os.listdir(far)) == sorted(names_), (os.listdir(near), os.listdir(far))
    assert os.path.isfile(os.path.join(top, names_[0]))


@check
def cleanup_file_still_open():
    """A stopped ffmpeg lets go of its files a moment after Cancel: they must still be removed."""
    d = tempfile.mkdtemp(dir=TMP)
    touch(os.path.join(d, f"Song [abc {TAG}].webm"))
    held = open(os.path.join(d, f"Song [abc {TAG}].mp3"), "wb")
    threading.Timer(0.7, held.close).start()
    engine.cleanup_tag([d], TAG)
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

    # Every frame's grey level is its number (from 16 up, starting again after 200), and the tone rises 100 Hz
    # each second, so a cut can be checked to the frame. Only one keyframe every 10 seconds.
    for args, name in ((["-f", "lavfi", "-i", "color=black:size=64x64:rate=25:duration=20,format=yuv420p,"
                         "geq=lum='16+mod(N,200)':cb=128:cr=128", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-g", "250",
                         "-crf", "1"], "grey.mp4"),
                       (["-f", "lavfi", "-i", "aevalsrc='0.5*sin(2*PI*(300+100*floor(t))*t)':d=20:s=44100",
                         "-c:a", "aac", "-b:a", "128k"], "tone.m4a")):
        subprocess.run([ff, "-y", *args, "-movflags", "+faststart", os.path.join(root, name)], **nw)
    # An odd size, and sound that really ends after 5 seconds.
    subprocess.run([ff, "-y", "-f", "lavfi", "-i", "testsrc=duration=8:size=321x181:rate=25,format=yuv444p", "-c:v",
                    "libx264", os.path.join(root, "odd.mp4")], **nw)
    subprocess.run([ff, "-y", "-i", os.path.join(root, "tone.m4a"), "-t", "5", "-c", "copy",
                    os.path.join(root, "short.m4a")], **nw)
    os.mkdir(os.path.join(root, "hls"))
    subprocess.run([ff, "-y", "-f", "lavfi", "-i", "testsrc=duration=8:size=64x64:rate=25", "-f", "lavfi", "-i",
                    "sine=duration=8", "-c:v", "libx264", "-g", "25", "-c:a", "aac", "-hls_time", "2",
                    "-hls_playlist_type", "vod", os.path.join(root, "hls", "v.m3u8")], **nw)
    subprocess.run([ff, "-y", "-i", os.path.join(root, "grey.mp4"), "-i", os.path.join(root, "tone.m4a"), "-c",
                    "copy", "-movflags", "+faststart", os.path.join(root, "both.mp4")], **nw)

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
            return super().translate_path(path.replace("/slow/", "/").replace("/dying/", "/").replace("/secret/", "/"))

        def do_GET(self):  # with "Range: bytes=N-", so a paused download can continue (Resume)
            if "/secret/" in self.path and "sid=1" not in (self.headers.get("Cookie") or ""):
                return self.send_error(403)
            rng = self.headers.get("Range", "")
            if not rng.startswith("bytes="):
                _SERVER.setdefault("asked", []).append((self.path, 0, None))
                return super().do_GET()
            start, _, last = rng[6:].partition("-")
            start = int(start or 0)
            _SERVER.setdefault("ranges", []).append(start)
            _SERVER.setdefault("asked", []).append((self.path, start, int(last) if last else None))
            path = self.translate_path(self.path)
            size = os.path.getsize(path)
            if start >= size:
                return self.send_error(416)
            end = min(int(last), size - 1) if last else size - 1
            self.send_response(206)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Range", f"bytes {start}-{end}/{size}")
            self.send_header("Content-Length", str(end + 1 - start))
            self.send_header("Accept-Ranges", "bytes")
            self.end_headers()
            with open(path, "rb") as f:
                f.seek(start)
                try:
                    if "/dying/" in self.path:  # a connection that breaks off and never comes back
                        if start < size // 2:
                            self.wfile.write(f.read(size // 2 - start))
                        self.wfile.flush()
                        self.connection.close()
                    elif last:
                        self.wfile.write(f.read(end + 1 - start))
                    else:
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


def run_info(info, ydl=None, **opt):
    """run_job with yt-dlp's real downloading, for a site that answers with `info`. Returns (events, folder);
    `ydl(y)` is called with the YoutubeDL object first."""
    import copy
    out = opt.pop("out_dir", None) or tempfile.mkdtemp(dir=TMP)
    ev: list[dict] = []
    real = yt_dlp.YoutubeDL.extract_info

    def extract_info(self, url, download=True, **k):
        if ydl:
            ydl(self)
        return self.process_ie_result({"id": "abc", "title": "T", "extractor": "t", "extractor_key": "T",
                                       "webpage_url": "http://127.0.0.1/", **copy.deepcopy(info)}, download=download)
    yt_dlp.YoutubeDL.extract_info = extract_info
    try:
        engine.run_job(Job(1, "https://example.com/v", Options(out_dir=out, **{"tag": TAG, **opt}),
                           cancel=threading.Event()), lambda **k: ev.append(k))
    finally:
        yt_dlp.YoutubeDL.extract_info = real
    return ev, out


def two_streams(**kw):
    """A video of 20 seconds with its picture and sound in two streams."""
    u = local_server()["url"]
    return {"duration": 20, "formats": [
        {"format_id": "140", "url": u + "/tone.m4a", "ext": "m4a", "vcodec": "none", "acodec": "mp4a.40.2", "abr": 128,
         "protocol": "http"},
        {"format_id": "137", "url": u + "/grey.mp4", "ext": "mp4", "vcodec": "avc1.640028", "acodec": "none",
         "height": 1080, "width": 1920, "fps": 25, "protocol": "http", "tbr": 500}], **kw}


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
def progress_one_bar():
    """Picture and sound arrive one after the other: one bar for both, which never goes back."""
    real, engine.PROGRESS_EVERY = engine.PROGRESS_EVERY, 0
    merge = yt_dlp.postprocessor.FFmpegMergerPP.run
    try:
        ev, out = run_info(two_streams())
        # the same, with the picture already there from an earlier run
        out2 = tempfile.mkdtemp(dir=TMP)
        run_info(two_streams(), ydl=broken_merge, out_dir=out2)
        yt_dlp.postprocessor.FFmpegMergerPP.run = merge
        assert any(f.endswith(".f137.mp4") for f in os.listdir(out2)), os.listdir(out2)
        again, _ = run_info(two_streams(), out_dir=out2)
    finally:
        engine.PROGRESS_EVERY = real
        yt_dlp.postprocessor.FFmpegMergerPP.run = merge
    assert ev[-1]["status"] == "done" and ev[-1]["detail"].startswith("Done · 1080p H.264"), ev[-1]
    assert os.listdir(out) == ["T - 1080p.mp4"] and os.listdir(out2) == ["T - 1080p.mp4"], (os.listdir(out), os.listdir(out2))
    down = [e for e in ev if e.get("status") == "downloading"]
    bar = [e["progress"] for e in down]
    assert bar == sorted(bar) and bar[-1] == 1 and bar.count(1) == 1, bar
    words_ = [next(w for w in ("video", "audio") if w in e["detail"].split(" · ")) for e in down]
    assert words_ == sorted(words_, reverse=True) and set(words_) == {"video", "audio"}, words_
    assert all(e["detail"].startswith("1080p H.264 · ") for e in down), down[0]
    first_sound = bar[words_.index("audio")]
    assert 0.02 < first_sound < 0.9, first_sound
    assert ev[-1]["progress"] == 1 and again[-1]["status"] == "done" and "Already" not in again[-1]["detail"], again[-1]


class _Stop(yt_dlp.postprocessor.common.PostProcessor):
    """A step after the download that fails, as on a full disk."""
    def run(self, info):
        raise yt_dlp.utils.PostProcessingError("stopped here")


def broken_merge(y):
    def run(self, info):
        raise yt_dlp.utils.PostProcessingError("stopped here")
    real = y.dl

    def dl(name, info, *a, **k):  # once the download has begun, this object's merge step fails
        yt_dlp.postprocessor.FFmpegMergerPP.run = run
        return real(name, info, *a, **k)
    y.dl = dl


@check
def failed_keeps_its_files():
    """After a failure the unfinished files stay for Try again; removing the row takes them away, all of them."""
    out = tempfile.mkdtemp(dir=TMP)
    touch(os.path.join(out, "T [abc].mp4"))
    # A late step fails: the merged file is kept, not handed over as finished, and the next try goes on from it.
    ev, _ = run_info(two_streams(), ydl=lambda y: y.add_post_processor(_Stop(), when="post_process"), out_dir=out)
    assert ev[-1]["status"] == "error" and f"T - 1080p [abc {TAG}].mp4" in os.listdir(out), (ev[-1], os.listdir(out))
    local_server()["asked"] = []
    ev, _ = run_info(two_streams(), out_dir=out)
    assert ev[-1]["status"] == "done" and not _SERVER["asked"], (ev[-1], _SERVER["asked"])
    os.remove(ev[-1]["filepath"])
    assert os.listdir(out) == ["T [abc].mp4"], os.listdir(out)
    # Joining picture and sound fails: both are kept.
    merge = yt_dlp.postprocessor.FFmpegMergerPP.run
    try:
        ev, _ = run_info(two_streams(), ydl=broken_merge, out_dir=out)
    finally:
        yt_dlp.postprocessor.FFmpegMergerPP.run = merge
    assert ev[-1]["status"] == "error" and "stopped here" in ev[-1]["detail"], ev[-1]
    left = [f for f in os.listdir(out) if TAG in f]
    assert {f.split("]")[1] for f in left} >= {".f137.mp4", ".f140.m4a"}, left
    assert {e["file"] for e in ev if "file" in e} >= {os.path.join(out, f"T - 1080p [abc {TAG}].f{n}")
                                                      for n in ("137.mp4", "140.m4a")}, ev
    engine.JobProcess(Job(1, "https://example.com/v", Options(out_dir=out, tag=TAG))).cleanup()
    assert os.listdir(out) == ["T [abc].mp4"], os.listdir(out)


@check
def helper_same_video_side_by_side():
    """The same version of the same video twice at once: two complete files."""
    s = local_server()
    out, got = tempfile.mkdtemp(dir=TMP), [None, None]

    def go(i):
        time.sleep(i * 1.5)
        got[i] = run_helper(s["url"] + "/slow/long.mp4", Options(out_dir=out, tag=engine.new_tag()))[0][-1]
    ts = [threading.Thread(target=go, args=(i,)) for i in (0, 1)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert [g["status"] for g in got] == ["done", "done"], got
    assert sorted(os.listdir(out)) == ["long (2).mp4", "long.mp4"], os.listdir(out)
    assert len({g["filepath"] for g in got}) == 2, got


@check
def helper_old_song_survives():
    """A song an older version saved as "Title [id].mp3" is neither replaced nor removed."""
    s = local_server()
    out = tempfile.mkdtemp(dir=TMP)
    old = os.path.join(out, "long [long].mp3")
    with open(old, "w") as f:
        f.write("my old song")

    def converting(e, p):
        return e.get("detail") == "Converting audio…"
    for stop, tag in ((converting, ""), (converting, engine.new_tag()), (None, "")):  # "": the row is an old one too
        for f in os.listdir(out):
            if f != "long [long].mp3":
                os.remove(os.path.join(out, f))
        ev, _ = run_helper(s["url"] + "/long.mp4", Options(out_dir=out, mode="audio", tag=tag), stop_when=stop)
        assert ev[-1]["status"] == ("cancelled" if stop else "done"), ev[-1]
        with open(old) as f:
            assert f.read() == "my old song"
        assert sorted(os.listdir(out)) == (["long [long].mp3"] if stop else ["long [long].mp3", "long.mp3"]), os.listdir(out)


@check
def subtitles_are_a_note():
    """Subtitles that are missing, can't be fetched or can't be converted: the video is finished and says so."""
    s = local_server()
    with open(os.path.join(s["root"], "good.vtt"), "w", encoding="utf-8") as f:
        f.write("WEBVTT\n\n00:00:03.000 --> 00:00:03.500\nfirst\n")
    with open(os.path.join(s["root"], "broken.vtt"), "wb") as f:
        f.write(bytes(range(256)))

    def subs(**langs):
        return {k.replace("_", "-"): [{"url": f"{s['url']}/{v}", "ext": "vtt"}] for k, v in langs.items()}
    ask = {"subtitles": True, "sub_langs": ["en", "ar", "fr"]}
    ev, out = run_info(two_streams(subtitles=subs(en="good.vtt", fr="broken.vtt")), **ask)
    assert ev[-1]["status"] == "done", ev[-1]
    assert ev[-1]["note"] == ("Subtitles in Arabic aren't available for this video. "
                              "Subtitles in French couldn't be downloaded."), ev[-1]
    assert sorted(os.listdir(out)) == ["T - 1080p.en.srt", "T - 1080p.mp4"], os.listdir(out)
    # An unfinished .ttml file is broken in a way of its own.
    with open(os.path.join(s["root"], "broken.ttml"), "w", encoding="utf-8") as f:
        f.write('<tt xmlns="http://www.w3.org/ns/ttml"><body><div><p begin="0s" end="1s">Hel')
    for more in ({}, {"parts": [[2, 4]]}):
        ev, out = run_info(two_streams(subtitles={**subs(en="good.vtt"), "fr": [{"url": s["url"] + "/broken.ttml",
                                                                                 "ext": "ttml"}]}),
                           subtitles=True, sub_langs=["en", "fr"], **more)
        assert ev[-1]["status"] == "done" and ev[-1]["note"] == "Subtitles in French couldn't be downloaded.", ev[-1]
        assert len(os.listdir(out)) == 2, os.listdir(out)
    ev, out = run_info(two_streams(subtitles=subs(en="gone.vtt", fr="good.vtt", ar="good.vtt")), **ask)
    assert ev[-1]["status"] == "done" and ev[-1]["note"] == "Subtitles in English couldn't be downloaded.", ev[-1]
    assert sorted(os.listdir(out)) == ["T - 1080p.ar.srt", "T - 1080p.fr.srt", "T - 1080p.mp4"], os.listdir(out)
    ev, out = run_info(two_streams(), **{**ask, "sub_langs": ["en"]})
    assert ev[-1]["status"] == "done" and ev[-1]["note"] == "Subtitles in English aren't available for this video.", ev[-1]
    ev, out = run_info(two_streams(subtitles=subs(en="good.vtt", ar="good.vtt", fr="good.vtt")), **ask)
    assert ev[-1]["status"] == "done" and "note" not in ev[-1] and len(os.listdir(out)) == 4, (ev[-1], os.listdir(out))
    # Parts of a video say the same.
    ev, out = run_info(two_streams(subtitles=subs(en="good.vtt", fr="broken.vtt")), parts=[[2, 4]], **ask)
    assert ev[-1]["status"] == "done" and "Arabic aren't" in ev[-1]["note"] and "French couldn't" in ev[-1]["note"], ev[-1]
    assert sorted(os.listdir(out)) == ["T - 0m02s to 0m04s - 1080p.en.srt", "T - 0m02s to 0m04s - 1080p.mp4"], os.listdir(out)


@check
def subtitles_with_own_ffmpeg():
    """A PC without an ffmpeg of its own: the one that comes with the app turns the subtitles into .srt."""
    s, path = local_server(), os.environ["PATH"]
    with open(os.path.join(s["root"], "own.vtt"), "w", encoding="utf-8") as f:
        f.write("WEBVTT\n\n00:00:03.000 --> 00:00:03.500\nfirst\n")
    keep = [p for p in path.split(os.pathsep) if p and not os.path.isfile(os.path.join(p, "ffmpeg.exe"))]
    os.environ["PATH"] = os.pathsep.join(keep)
    try:
        for more in ({}, {"parts": [[2, 4]]}):
            ev, out = run_info(two_streams(subtitles={"en": [{"url": s["url"] + "/own.vtt", "ext": "vtt"}]}),
                               subtitles=True, sub_langs=["en"], **more)
            assert ev[-1]["status"] == "done" and "note" not in ev[-1], ev[-1]
            assert [f for f in os.listdir(out) if f.endswith(".en.srt")], os.listdir(out)
    finally:
        os.environ["PATH"] = path


@check
def subtitles_that_stay_open():
    """Another program holds a subtitle file when it should get its final name: it is tried again; if that doesn't
    help the file stays, and the row says so."""
    s = local_server()
    with open(os.path.join(s["root"], "held.vtt"), "w", encoding="utf-8") as f:
        f.write("WEBVTT\n\n00:00:03.000 --> 00:00:03.500\nfirst\n")
    real, wait = os.rename, engine.CLEANUP_WAIT
    for times, more in ((3, {}), (9999, {}), (9999, {"parts": [[2, 4]]})):
        left = [times]

        def rename(a, b):
            if b.endswith(".srt") and left[0]:
                left[0] -= 1
                raise PermissionError(13, "in use")
            return real(a, b)
        os.rename, engine.CLEANUP_WAIT = rename, 1.0
        try:
            ev, out = run_info(two_streams(subtitles={"en": [{"url": s["url"] + "/held.vtt", "ext": "vtt"}]}),
                               subtitles=True, sub_langs=["en"], **more)
        finally:
            os.rename, engine.CLEANUP_WAIT = real, wait
        name = os.path.splitext(os.path.basename(ev[-1]["filepath"]))[0]
        srt = f"{name}.en.srt" if times == 3 else f"{name} [abc {TAG}].en.srt"
        assert ev[-1]["status"] == "done" and sorted(os.listdir(out)) == sorted([name + ".mp4", srt]), (ev[-1], os.listdir(out))
        assert ("note" in ev[-1]) == (times != 3) and "English" in ev[-1].get("note", "English"), ev[-1]
    # The same when the app has to finish it, because the helper was stopped right after the video's rename.
    out = tempfile.mkdtemp(dir=TMP)
    stem = os.path.join(out, f"T [x {TAG}]")
    touch(os.path.join(out, "T.mp4"), stem + ".en.srt", stem + ".f1.mp4.src")
    proc = engine.JobProcess(Job(1, "https://youtu.be/x", Options(out_dir=out, tag=TAG)))
    proc._moves = [[stem + ".mp4", os.path.join(out, "T.mp4")], [stem + ".en.srt", os.path.join(out, "T.en.srt")]]
    proc._ending = {"status": "done", "filepath": os.path.join(out, "T.mp4"), "note": "Something."}
    engine.CLEANUP_WAIT = 0.3
    try:
        with open(stem + ".en.srt", "rb"):  # (Windows doesn't rename an open file)
            end = proc._settle()
    finally:
        engine.CLEANUP_WAIT = wait
    assert end["note"].startswith("Something. Windows couldn't rename the subtitles in English"), end
    assert sorted(os.listdir(out)) == ["T [x " + TAG + "].en.srt", "T.mp4"], os.listdir(out)


@check
def another_version_is_a_note():
    """The picked version has gone: the row says what it got instead."""
    pick = {"format_id": "299+140", "merge": "mp4", "family": "H.264"}
    ev, _ = run_info(two_streams(), height=1440, **pick)
    assert ev[-1]["status"] == "done" and ev[-1]["note"] == "1440p wasn't available any more, so this is 1080p.", ev[-1]
    ev, _ = run_info(two_streams(), height=1440, parts=[[2, 4]], **pick)
    assert ev[-1]["note"] == "1440p wasn't available any more, so this is 1080p.", ev[-1]
    ev, _ = run_info(two_streams(), height=1080, **{**pick, "family": "VP9"})
    assert ev[-1]["note"] == "The VP9 version wasn't available any more, so this is H.264.", ev[-1]
    ev, _ = run_info(two_streams(), height=1080, fps=60, **pick)
    assert ev[-1]["note"] == "60 frames per second wasn't available any more, so this is 25.", ev[-1]
    ev, _ = run_info(two_streams(), height=1080, fps=25, hdr=True, **pick)
    assert ev[-1]["note"] == "The HDR version wasn't available any more, so this is without HDR.", ev[-1]
    for same in ({**pick, "height": 1080}, {**pick, "format_id": "137+140", "height": 1080}, {"quality": "360p"},
                 {**pick, "height": 1080, "fps": 25}):
        ev, _ = run_info(two_streams(), **same)
        assert ev[-1]["status"] == "done" and "note" not in ev[-1], (same, ev[-1])


@check
def lists_download_nothing():
    """A link that turns out to be a list: not one of its videos is read or downloaded, nor its long list of links."""
    one = {"id": "v1", "title": "One", "extractor": "t", "extractor_key": "T", "webpage_url": "http://127.0.0.1/1",
           **two_streams()}
    for kind in ("playlist", "multi_video"):
        for more in ({}, {"parts": [[2, 4]]}, {"mode": "audio"}):
            read = []

            def entries():
                for n in range(3):
                    read.append(n)
                    yield dict(one, id=f"v{n}")
            local_server()["asked"] = []
            real = yt_dlp.YoutubeDL.extract_info
            yt_dlp.YoutubeDL.extract_info = lambda self, url, download=True, **k: self.process_ie_result(
                {"_type": kind, "id": "L", "title": "Many", "extractor": "t", "extractor_key": "T",
                 "webpage_url": "http://127.0.0.1/l", "entries": entries()}, download=download)
            ev, out = [], tempfile.mkdtemp(dir=TMP)
            try:
                engine.run_job(Job(1, "https://example.com/v", Options(out_dir=out, tag=TAG, **more)),
                               lambda **k: ev.append(k))
                info = engine.fetch_info("https://example.com/v")
            finally:
                yt_dlp.YoutubeDL.extract_info = real
            assert ev[-1]["status"] == "error" and ev[-1]["detail"] == engine.MANY_VIDEOS, ev[-1]
            assert os.listdir(out) == [] and not _SERVER["asked"] and not read, (os.listdir(out), _SERVER["asked"], read)
            assert info["is_playlist"] and info["title"] == "Many" and info["analysis"] is None, info


def playlist_run(gone=()):
    """run_job for a playlist of two videos; `gone`: the number(s) of those whose picture isn't there any more.
    Returns (events, folder)."""
    one = {"extractor": "t", "extractor_key": "T", **two_streams()}
    entries = [{**one, "id": f"v{n}", "title": f"V{n}", "webpage_url": f"http://127.0.0.1/{n}"} for n in (1, 2)]
    for n in [gone] if isinstance(gone, int) else gone:
        entries[n - 1] = {**entries[n - 1], "formats": [{**f, "url": f["url"].replace("grey", "nowhere")}
                                                        for f in one["formats"]]}
    ev, out, real = [], tempfile.mkdtemp(dir=TMP), yt_dlp.YoutubeDL.extract_info
    yt_dlp.YoutubeDL.extract_info = lambda self, url, download=True, **k: self.process_ie_result(
        {"_type": "playlist", "id": "L", "title": "List", "extractor": "t", "extractor_key": "T",
         "webpage_url": "http://127.0.0.1/l", "entries": entries}, download=download)
    try:
        engine.run_job(Job(1, "https://example.com/l", Options(out_dir=out, playlist=True, tag=TAG)),
                       lambda **k: ev.append(k))
    finally:
        yt_dlp.YoutubeDL.extract_info = real
    return ev, out


@check
def playlist_ends_well():
    """Every video of a playlist gets its tidy name, the bar never goes back, and the row leads to a file that exists."""
    ev, out = playlist_run()
    last = ev[-1]
    assert last["status"] == "done" and "2 of 2" in last["detail"] and os.path.isfile(last["filepath"]), last
    assert sorted(os.listdir(os.path.join(out, "List"))) == ["001 - V1 - 1080p.mp4", "002 - V2 - 1080p.mp4"]
    bar = [e["progress"] for e in ev if e.get("status") == "downloading"]
    assert bar and bar == sorted(bar), bar


@check
def resume_other_stream():
    """Between Pause and Resume the site changes what it gives: the file starts again and is one whole stream."""
    import shutil as sh
    s = local_server()
    name = os.path.join(s["root"], "swap.mp4")
    for first, second in (("grey.mp4", "both.mp4"), ("both.mp4", "grey.mp4")):
        sh.copyfile(os.path.join(s["root"], first), name)
        with open(name, "rb") as f:
            part = f.read()
        part = part[:len(part) // 2]
        out = tempfile.mkdtemp(dir=TMP)
        fmt = {"url": s["url"] + "/swap.mp4", "ext": "mp4", "vcodec": "avc1", "acodec": "mp4a", "protocol": "http"}

        def info(fid):
            return {"formats": [{**fmt, "format_id": fid}]}

        def half_way(y):  # breaks off at once, then the unfinished file is made to hold what a longer run would
            def stop(d):
                raise yt_dlp.utils.DownloadCancelled("paused")
            y.add_progress_hook(stop)

        def pause(fid):
            run_info(info(fid), ydl=half_way, out_dir=out)
            with open(os.path.join(out, next(x for x in os.listdir(out) if x.endswith(".part"))), "wb") as f:
                f.write(part)
        # the same stream: it goes on where it was
        pause("a")
        s["ranges"] = []
        ev, _ = run_info(info("a"), out_dir=out)
        assert ev[-1]["status"] == "done" and s["ranges"] == [len(part)], (ev[-1], s["ranges"])
        os.remove(ev[-1]["filepath"])
        # another file at the same address
        pause("a")
        sh.copyfile(os.path.join(s["root"], second), name)
        want = os.path.getsize(name)
        ev, _ = run_info(info("a"), out_dir=out)
        assert ev[-1]["status"] == "done", ev[-1]
        assert len(frames_of(ev[-1]["filepath"])) == 500, "a mix of two files"
        assert abs(os.path.getsize(ev[-1]["filepath"]) - want) < 9000, (os.path.getsize(ev[-1]["filepath"]), want)
        os.remove(ev[-1]["filepath"])
        # another version under the same file name
        pause("a")
        s["ranges"] = []
        ev, _ = run_info(info("b"), out_dir=out)
        assert ev[-1]["status"] == "done" and not [x for x in s["ranges"] if x], (ev[-1], s["ranges"])
        assert os.listdir(out) == ["T.mp4"], os.listdir(out)


@check
def made_again_under_the_same_number():
    """YouTube makes a stream again: same number, kind and size, other bytes. Neither half of the old one nor a
    complete video made from it is used."""
    s = local_server()

    def info(lmt):
        i = two_streams()
        for f in i["formats"]:
            f["url"] += f"?itag={f['format_id']}&lmt={lmt}"
        return i
    for lmt in (1, 2):  # joined, then a later step failed; the next try
        out = tempfile.mkdtemp(dir=TMP)
        ev, _ = run_info(info(1), ydl=lambda y: y.add_post_processor(_Stop(), when="post_process"), out_dir=out)
        assert ev[-1]["status"] == "error" and f"T - 1080p [abc {TAG}].mp4" in os.listdir(out), (ev[-1], os.listdir(out))
        s["asked"] = []
        ev, _ = run_info(info(lmt), out_dir=out)
        assert ev[-1]["status"] == "done" and bool(s["asked"]) == (lmt == 2), (lmt, ev[-1], s["asked"])
        assert os.listdir(out) == ["T - 1080p.mp4"], os.listdir(out)

    def half_way(y):
        def stop(d):
            raise yt_dlp.utils.DownloadCancelled("paused")
        y.add_progress_hook(stop)
    for lmt in (1, 2):  # paused in the middle of a stream
        out = tempfile.mkdtemp(dir=TMP)
        run_info(info(1), ydl=half_way, out_dir=out)
        part = next(x for x in os.listdir(out) if x.endswith(".part"))
        whole = "grey.mp4" if ".f137." in part else "tone.m4a"
        with open(os.path.join(s["root"], whole), "rb") as f, open(os.path.join(out, part), "wb") as g:
            g.write(f.read()[:5000])
        s["ranges"] = []
        ev, _ = run_info(info(lmt), out_dir=out)
        assert ev[-1]["status"] == "done" and (5000 in s["ranges"]) == (lmt == 1), (lmt, ev[-1], s["ranges"])


@check
def what_makes_a_stream_the_same():
    """Another spelling of the same address is the same stream; another size or making isn't. Only what a download
    makes is removed, and a note is never half written."""
    f = {"format_id": "140", "ext": "m4a", "vcodec": "none", "acodec": "mp4a", "filesize": 5}
    a, b, c, d = (engine._identity({**f, "url": "https://x.googlevideo.com/" + u}) for u in (
        "videoplayback?lmt=17&xtags=acont%3Doriginal%3Alang%3Den", "videoplayback?a=1&xtags=lang=en:acont=original&lmt=17",
        "videoplayback/lmt/17/xtags/lang%3Den%3Aacont%3Doriginal/x", "videoplayback?lmt=17&xtags=lang%3Dfr"))
    assert a == b == c and a != d and engine._same_stream(a, b) and not engine._same_stream(a, d), (a, b, c, d)
    assert engine._same_stream(a, {**a, "size": None}) and not engine._same_stream(a, {**a, "size": 6})
    assert not engine._same_stream(None, a) and not engine._same_stream({}, a)

    out = tempfile.mkdtemp(dir=TMP)
    stem = os.path.join(out, f"T [abc {TAG}]")

    class Y:
        def prepare_filename(self, info):
            return stem + ".mp4"
    info = {"requested_formats": [f, {**f, "format_id": "137", "filesize": 9}]}
    engine._same_streams_only(Y(), info)
    mine = [stem + ".mp4", stem + ".docx", stem + ".txt", stem + ".en.srt"]
    touch(*mine)
    engine._same_streams_only(Y(), info)
    assert all(map(os.path.isfile, mine)), os.listdir(out)
    info["requested_formats"][1]["filesize"] = 10
    engine._same_streams_only(Y(), info)
    assert not os.path.isfile(mine[0]) and all(map(os.path.isfile, mine[1:])), os.listdir(out)

    dump = engine.json.dump

    def ended(what, fh):  # the helper is ended while it writes
        fh.write('{"streams": [')
        raise KeyboardInterrupt
    before = engine._read_note(stem + ".src")
    engine.json.dump = ended
    try:
        engine._write_note(stem + ".src", {"streams": []})
        raise AssertionError("not reached")
    except KeyboardInterrupt:
        pass
    finally:
        engine.json.dump = dump
    assert before["streams"] and engine._read_note(stem + ".src") == before


@check
def helper_missing_piece():
    """One piece of the video can't be had: that is a failure, never a finished video with a hole."""
    s = local_server()
    gap = os.path.join(s["root"], "gap")
    shutil.copytree(os.path.join(s["root"], "hls"), gap)
    pieces = sorted(f for f in os.listdir(gap) if f.endswith(".ts"))
    missing = pieces[len(pieces) // 2]
    assert len(pieces) > 2
    for whole in (True, False):
        out = tempfile.mkdtemp(dir=TMP)
        if not whole:
            os.remove(os.path.join(gap, missing))
        s["asked"] = []
        ev, _ = run_helper(s["url"] + "/gap/v.m3u8", Options(out_dir=out, tag=engine.new_tag()))
        assert f"/gap/{missing}" in [x[0] for x in s["asked"]], ("that piece was never asked for", ev[-1], s["asked"])
        if whole:
            assert ev[-1]["status"] == "done" and os.listdir(out) == ["v.mp4"], (ev[-1], os.listdir(out))
    assert ev[-1]["status"] == "error", f"a piece is missing, and the row says {ev[-1]['status']}: {ev[-1]['detail']}"
    assert "v.mp4" not in os.listdir(out), os.listdir(out)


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
    for tag in ("", engine.new_tag()):  # one saved by 1.9.0, and a new one
        out = tempfile.mkdtemp(dir=TMP)
        ev, proc = run_helper(s["url"] + "/slow/long.mp4", Options(out_dir=out, tag=tag), pause=True,
                              stop_when=lambda e, p: e.get("status") == "downloading" and e.get("progress", 0) > 0.05)
        assert ev[-1]["status"] == "paused" and engine.job_tag(proc.job.opts), ev[-1]
        tag, left = proc.job.opts.tag, os.listdir(out)
        assert any(f.endswith(".part") for f in left), f"Pause should keep the .part file: {left}"
        s.pop("ranges", None)
        ev, proc = run_helper(s["url"] + "/slow/long.mp4", Options(out_dir=out, resumed=True, tag=tag))
        assert ev[-1]["status"] == "done" and ev[-1]["detail"].startswith("Done"), ev[-1]
        assert s.get("ranges") and s["ranges"][0] > 0, f"Resume started from the beginning: {s.get('ranges')}"
        files = os.listdir(out)
        assert files == ["long.mp4"], files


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


# --------------------------------------------------------------------------- #
# Only parts of a video (parts.py)
# --------------------------------------------------------------------------- #
def frames_of(path) -> list:
    """The number of each frame of a cut from grey.mp4 (its grey level)."""
    import subprocess
    r = subprocess.run([engine.find_ffmpeg(), "-v", "error", "-i", path, "-map", "0:v:0", "-fps_mode", "passthrough",
                        "-f", "rawvideo", "-pix_fmt", "yuv420p", "pipe:1"], capture_output=True,
                       creationflags=engine.NO_WINDOW, check=True).stdout
    one = 64 * 64  # the grey plane; the two colour planes after it are half its size together
    return [round(sum(r[i:i + one]) / one) - 16 for i in range(0, len(r), one * 3 // 2)]


def tone_at(path, sec) -> int:
    """The second of tone.m4a that is heard at `sec` of a file."""
    import array
    import subprocess
    r = subprocess.run([engine.find_ffmpeg(), "-v", "error", "-i", path, "-ss", str(sec), "-t", "0.2", "-map", "0:a:0",
                        "-ac", "1", "-ar", "44100", "-f", "s16le", "pipe:1"], capture_output=True,
                       creationflags=engine.NO_WINDOW, check=True).stdout
    a = array.array("h", r)
    crossings = sum(1 for x, y in zip(a, a[1:]) if (x < 0) != (y < 0))
    return round((crossings / 2 / (len(a) / 44100) - 300) / 100)


@check
def part_times():
    p = engine.parts_mod
    for text, sec in (("4:12", 252), ("1:02:33", 3753), ("252", 252), (" 0:12.5 ", 12.5), ("0:12,5", 12.5),
                      ("90:00", 5400), ("", None), ("4:72", None), ("1:75:00", None), ("abc", None), ("-5", None),
                      ("4:12:", None)):
        assert p.parse_time(text) == sec, (text, p.parse_time(text))
    for sec, text in ((252, "4:12"), (3753, "1:02:33"), (12.4, "0:12.4"), (59.97, "1:00"), (0, "0:00")):
        assert p.fmt_time(sec) == text, (sec, p.fmt_time(sec))
    # in order, inside the video, never overlapping, nothing too short, nothing that isn't a number
    assert p.clean([[50, 60], [10, 20], [15, 30]], 55) == [[10, 20], [20, 30], [50, 55]]
    assert p.clean([[5, 5.2], [float("nan"), 9]], 55) == [] and p.clean("nonsense") == [] and p.clean(None) == []
    assert p.is_whole([[0, 55]], 55) and not p.is_whole([[0, 50]], 55) and not p.is_whole([[0, 55]], None)


@check
def part_names():
    one, two = [[252, 397]], [[252, 397], [500, 510]]
    a = file_name(Options(parts=one), id="abc", title="T", height=1080, ext="mp4")
    assert a.startswith("T - 4m12s to 6m37s - 1080p [abc p") and a.endswith("].mp4"), a
    b = file_name(Options(parts=two), id="abc", title="T", height=1080, ext="mp4")
    assert b.startswith("T - 2 parts - 1080p [abc p"), b
    c = file_name(Options(parts=[[252, 397], [500, 511]]), id="abc", title="T", height=1080, ext="mp4")
    assert b != c, "two different choices must not share a name while they are made"
    assert file_name(Options(parts=[[3753, 3800]], mode="audio"), id="abc", title="T", ext="mp3").startswith(
        "T - 1h02m33s to 1h03m20s [abc p")


@check
def part_subtitles():
    srt = ("1\n00:00:01,000 --> 00:00:03,000\nbefore\n\n2\n00:00:09,000 --> 00:00:11,500\nstarts early\nsecond line"
           "\n\n3\n00:00:30,000 --> 00:00:31,000\nin part two\n\n4\n01:00:00,000 --> 01:00:02,000\nlate\n")
    out = engine.parts_mod.cut_srt(srt, [[10, 14], [29, 33]])
    assert out == ("1\n00:00:00,000 --> 00:00:01,500\nstarts early\nsecond line\n\n"
                   "2\n00:00:05,000 --> 00:00:06,000\nin part two\n"), out
    short = engine.parts_mod.cut_srt(srt, [[10, 14], [29, 33]], [1.0, 1.5])  # both came out shorter
    assert "00:00:00,000 --> 00:00:01,000" in short and "00:00:02,000 --> 00:00:02,500\nin part two" in short, short
    late = engine.parts_mod.cut_srt(srt, [[10, 14], [29, 33]], [4.2, 4])  # the first piece came out longer
    assert "00:00:05,200 --> 00:00:06,200\nin part two" in late, late
    assert engine.parts_mod.cut_srt(srt.replace("\n", "\r\n"), [[10, 14]]).count("-->") == 1


@check
def parts_cut_exactly():
    """Three parts from separate picture and sound streams: every frame right, sound in step, no leftovers."""
    s = local_server()
    out = tempfile.mkdtemp(dir=TMP)
    info = {"title": "It's a test", "duration": 20, "requested_formats": [
        {"url": s["url"] + "/grey.mp4", "vcodec": "avc1", "acodec": "none",
         "downloader_options": {"http_chunk_size": 20000}},
        {"url": s["url"] + "/tone.m4a", "vcodec": "none", "acodec": "mp4a"}]}
    seen = []
    parts = [[1.2, 3.2], [5, 6.4], [17.6, 20]]
    stem = os.path.join(out, "It's 100% [x p1]")
    path = engine.parts_mod.cut(engine.find_ffmpeg(), info, parts, stem, progress=lambda **k: seen.append(k))
    assert os.listdir(out) == ["It's 100% [x p1].mp4"], os.listdir(out)
    got = frames_of(path)
    want = [n % 200 for a, b in parts for n in range(round(a * 25), round(b * 25))]
    off = [(i, g, w) for i, (g, w) in enumerate(zip(got, want)) if g != w]
    assert len(got) == len(want) and not off, (len(got), len(want), off[:5])
    # new video: 0-2 is second 1.2-3.2, 2-3.4 is 5-6.4, 3.4-5.8 is 17.6-20
    for at, second in ((0.3, 1), (1.1, 2), (2.1, 5), (3.1, 6), (3.5, 17), (4.6, 18), (5.4, 19)):
        assert tone_at(path, at) == second, (at, second, tone_at(path, at))
    done = [k["done"] for k in seen if "done" in k]
    assert done == sorted(done) and done[-1] > 0.9 and seen[-1]["joining"], seen[-3:]
    assert [round(x, 1) for x in seen[-1]["lengths"]] == [2, 1.4, 2.4], seen[-1]


@check
def parts_between_frames():
    """Times that fall between two frames: exactly the frames from the start up to the end, none more or less."""
    s = local_server()
    out = tempfile.mkdtemp(dir=TMP)
    info = {"title": "T", "duration": 20, "url": s["url"] + "/both.mp4", "vcodec": "avc1", "acodec": "mp4a"}
    for a, b in ((1.1, 2.1), (1.1, 2.3), (0.13, 1.2), (2.5, 4.7), (3.337, 5.001), (0.04, 1.05)):
        path = engine.parts_mod.cut(engine.find_ffmpeg(), info, [[a, b]], os.path.join(out, "T"))
        want = [n for n in range(200) if round(a * 1000) <= n * 40 < round(b * 1000)]
        got = frames_of(path)
        assert got == want, (a, b, got[:1], got[-1:], want[:1], want[-1:])


@check
def parts_only_fetched():
    """Only the chosen part is fetched, not the whole file."""
    s = local_server()
    out = tempfile.mkdtemp(dir=TMP)
    size = os.path.getsize(os.path.join(s["root"], "tone.m4a"))
    _SERVER["asked"] = []
    engine.parts_mod.cut(engine.find_ffmpeg(), {
        "title": "T", "duration": 20, "url": s["url"] + "/tone.m4a", "vcodec": "none", "acodec": "mp4a",
        "downloader_options": {"http_chunk_size": 10000}}, [[15, 16]], os.path.join(out, "T"), audio=("mp3", "128"))
    asked = [(a, b) for _, a, b in _SERVER["asked"]]
    assert asked and all(b is not None for _, b in asked), asked
    got = sum(min(b, size - 1) + 1 - a for a, b in asked)
    assert got < size * 0.5, (got, size, asked)


class _Site:
    """Two stand-in servers for ahead.py, holding the same bytes. The first crawls inside `cold`; `rate` is the
    speed of the whole line in bytes per second, shared by everything on it."""

    def __init__(self, data, cold=(0, 0), rate=0, status=206, second_waits=0, shift=0, slows=0):
        self.data, self.cold, self.rate, self.status = data, cold, rate, status
        self.second_waits, self.shift, self.slows = second_waits, shift, slows
        self.asked, self.sent, self.lock = [], 0, threading.Lock()

    def open_url(self, url, headers):
        a, b = map(int, headers["Range"][6:].split("-"))
        self.asked.append((url, a, b))
        site = self
        if url == "second":
            time.sleep(self.second_waits)
        elif self.shift and a:
            a, b = a - self.shift, b - self.shift

        class Answer:
            status = site.status if url == "first" else 206
            headers = {"Content-Range": f"bytes {a}-{min(b, len(site.data) - 1)}/{len(site.data)}"}
            at = a

            def read(self, n):
                if url == "first" and site.cold[0] <= self.at < site.cold[1]:
                    n = min(n, 2000)
                    time.sleep(0.1)
                d = site.data[self.at:min(b + 1, self.at + n)]
                self.at += len(d)
                rate = site.rate if not site.slows or site.sent < site.slows else site.rate / 20
                if rate:
                    with site.lock:
                        time.sleep(len(d) / rate)
                site.sent += len(d)
                return d

            def close(self):
                pass
        return Answer()

    def read(self, second="second", start=0, stop=None, rate=3000):
        """What ffmpeg would get from `start` on; it hangs up after `stop` bytes."""
        import urllib.request
        server = engine.parts_mod.ahead.Server()
        try:
            u = server.add(engine.parts_mod.ahead.Stream("first", {}, self.open_url, rate, second))
            with urllib.request.urlopen(urllib.request.Request(u, headers={"Range": f"bytes={start}-"}), timeout=60) as r:
                return r.read(stop) if stop else r.read()
        finally:
            server.close()


@check
def ahead_crawling_stretch():
    """A stretch the first server has to pull in first comes from the second one, and nothing else does."""
    data = os.urandom(9_000_000)
    site = _Site(data, cold=(4_000_000, 5_000_000))  # 50 seconds on the first server alone
    t0 = time.monotonic()
    assert site.read() == data
    spent = time.monotonic() - t0
    assert spent < 8, spent
    again = [(a, b) for u, a, b in site.asked if u == "second"]
    assert again and all(b >= 4_000_000 and a < 5_000_000 for a, b in again), again
    site = _Site(data[:3_000_000], cold=(1_000_000, 1_100_000))
    assert site.read(second=None) == data[:3_000_000]  # no second server: slower, still whole


@check
def ahead_slow_line():
    """When the line itself is slow, nothing is fetched twice."""
    data = os.urandom(4_000_000)
    site = _Site(data, rate=500_000)
    assert site.read() == data
    assert not [x for x in site.asked if x[0] == "second"] and site.sent == len(data), (site.sent, site.asked)
    site = _Site(data, rate=10_000_000, slows=2_000_000)  # quick at first, then the line gets slow
    assert site.read() == data
    assert site.sent < len(data) * 1.5, site.sent


@check
def ahead_only_near():
    """A reader that hangs up has made it fetch only what was just ahead, and only from where it started."""
    data = os.urandom(30_000_000)
    site = _Site(data, rate=20_000_000)
    assert site.read(start=5_000_000, stop=2_000_000) == data[5_000_000:7_000_000]
    time.sleep(1)
    assert site.sent < 2_000_000 + 8 * 600_000 and min(a for _, a, _ in site.asked) == 5_000_000, site.sent


@check
def ahead_refused():
    """The first server refuses: the second one is asked. Both refuse: the reader hears why, and soon."""
    import urllib.error
    data = os.urandom(1_000_000)
    assert _Site(data, status=403).read() == data
    assert _Site(data, status=403, second_waits=1.5).read() == data, "gave up while the second server was at it"
    t0 = time.monotonic()
    try:
        _Site(data, status=403).read(second=None)
        raise AssertionError("no error")
    except urllib.error.HTTPError as e:
        assert e.code == 403 and time.monotonic() - t0 < 5, (e.code, time.monotonic() - t0)


@check
def ahead_wrong_bytes():
    """An answer with other bytes than were asked for is never passed on."""
    data = os.urandom(1_000_000)
    assert _Site(data, shift=5000).read() == data
    assert _Site(data).read(start=990_000) == data[990_000:]


@check
def ahead_stops_when_closed():
    """After ffmpeg jumps or ends, nothing keeps fetching."""
    ahead = engine.parts_mod.ahead
    site = _Site(os.urandom(6_000_000), cold=(0, 6_000_000))
    before = set(threading.enumerate())
    server = ahead.Server()
    u = server.add(ahead.Stream("first", {}, site.open_url, 3000, None))
    import http.client
    port, path = u.split(":")[2].split("/")
    for start in (0, 3_000_000):  # the second question makes the first one pointless
        c = http.client.HTTPConnection("127.0.0.1", int(port))
        c.request("GET", "/" + path, headers={"Range": f"bytes={start}-"})
        time.sleep(0.5)
    n = site.sent
    time.sleep(1)
    assert site.sent - n < 40_000, f"{site.sent - n} bytes: two answers at once"
    server.close()
    time.sleep(1)
    left = [t for t in threading.enumerate() if t not in before]
    assert not left, left


@check
def ahead_second_address():
    f = engine.parts_mod.ahead.second_address
    u = "https://rr3---sn-aaa.googlevideo.com/videoplayback?mn=sn-aaa%2Csn-b-1&fvip=2&sig=x%3D"
    assert f(u) == "https://rr2---sn-b-1.googlevideo.com/videoplayback?mn=sn-aaa%2Csn-b-1&fvip=2&sig=x%3D", f(u)
    for bad in (u.replace("googlevideo.com", "example.com"), u.replace("%2Csn-b-1", ""), u.replace("fvip=2&", ""),
                u.replace("sn-b-1", "evil.com/x"), u.replace("googlevideo.com", "googlevideo.com.evil.com")):
        assert f(bad) is None, bad


@check
def parts_read_ahead():
    """The same cut, read ahead: the same length, only the part is fetched, and a lost line is an error."""
    from yt_dlp.networking import Request
    why = engine.parts_mod._why
    assert "Network" in why("[in#1 @ 0000023f40303ac0] Error opening http://127.0.0.1:54033/: I/O error")
    assert "refused" in why("Server returned 403") and "refused" in why("HTTP error 403 Forbidden")
    s, ff, out = local_server(), engine.find_ffmpeg(), tempfile.mkdtemp(dir=TMP)
    chunk = {"downloader_options": {"http_chunk_size": 10485760}}
    with engine.yt_dlp.YoutubeDL({"quiet": True}) as ydl:
        def cut(video, sound, parts):
            return engine.parts_mod.cut(ff, {"title": "T", "duration": 20, "requested_formats": [
                {"url": s["url"] + video, "vcodec": "avc1", "acodec": "none", **chunk},
                {"url": s["url"] + sound, "vcodec": "none", "acodec": "mp4a", **chunk}]}, parts,
                os.path.join(out, "T"), open_url=lambda u, h: ydl.urlopen(Request(u, headers=h)))
        path = cut("/grey.mp4", "/tone.m4a", [[2, 4], [13, 16.4]])
        for kind in "va":
            assert abs(engine.parts_mod.track_length(ff, path, kind) - 5.4) < 0.1, kind
        os.remove(path)
        for a, b in (("/grey.mp4", "/dying/tone.m4a"), ("/dying/grey.mp4", "/tone.m4a")):
            try:
                cut(a, b, [[2, 18]])
                raise AssertionError(f"reported as finished: {a} + {b}")
            except engine.parts_mod.CutError as e:
                assert "Network" in str(e), e
            assert os.listdir(out) == [], os.listdir(out)


@check
def parts_sound_lost():
    """Only the sound's connection breaks off: the picture alone must not pass for the whole part."""
    s = local_server()
    out = tempfile.mkdtemp(dir=TMP)
    for a, b in (("/both.mp4", "/dying/tone.m4a"), ("/dying/grey.mp4", "/tone.m4a")):
        info = {"title": "T", "duration": 20, "requested_formats": [
            {"url": s["url"] + a, "vcodec": "avc1", "acodec": "none"},
            {"url": s["url"] + b, "vcodec": "none", "acodec": "mp4a"}]}
        try:
            engine.parts_mod.cut(engine.find_ffmpeg(), info, [[2, 18]], os.path.join(out, "T"))
            raise AssertionError(f"reported as finished: {a} + {b}")
        except engine.parts_mod.CutError as e:
            assert "Network" in str(e), e
        assert os.listdir(out) == [], os.listdir(out)


@check
def parts_too_short():
    """A part that isn't all there is an error, also a short one, and so is a joined file that lost something."""
    s = local_server()
    ff, out, p = engine.find_ffmpeg(), tempfile.mkdtemp(dir=TMP), engine.parts_mod
    info = {"title": "T", "duration": 60, "url": s["url"] + "/both.mp4", "vcodec": "avc1", "acodec": "mp4a", "fps": 25}

    def fails(info, parts, **k):
        try:
            p.cut(ff, info, parts, os.path.join(out, "T"), **k)
        except p.CutError as e:
            assert os.listdir(out) == [], os.listdir(out)
            return str(e)
        raise AssertionError(f"reported as finished: {parts} {k}")
    fails(info, [[19.5, 20.6]])  # the file ends at 20 although the site says 60
    fails(info, [[19.5, 20.6]], audio=("mp3", "128"))
    fails(info, [[2, 3], [18, 21]])
    real = p.run_ffmpeg

    def cut_off(cmd, on_time=None):  # ffmpeg ends "well", but the joined file is a second too short
        return real([*cmd[:-1], "-t", "2.2", cmd[-1]] if "concat" in cmd else cmd, on_time)
    p.run_ffmpeg = cut_off
    try:
        fails({**info, "duration": 20}, [[2, 3], [5, 7.2]])
        fails({**info, "duration": 20}, [[2, 3], [5, 7.2]], audio=("m4a", "128"))
    finally:
        p.run_ffmpeg = real
    # The real end of a video, a little before the length the site gives.
    path = p.cut(ff, {**info, "duration": 21}, [[15, 21]], os.path.join(out, "T"))
    assert len(frames_of(path)) == 125, len(frames_of(path))
    # Sound that really ends before the picture is no fault.
    path = p.cut(ff, {"title": "T", "duration": 20, "requested_formats": [
        {"url": s["url"] + "/grey.mp4", "vcodec": "avc1", "acodec": "none", "fps": 25},
        {"url": s["url"] + "/short.m4a", "vcodec": "none", "acodec": "mp4a"}]}, [[2, 9]], os.path.join(out, "T"))
    assert len(frames_of(path)) == 175 and 2.8 < p.track_length(ff, path, "a") < 7.1


@check
def parts_measured_to_the_last_frame():
    """Few pictures a second, no sound, times between two pictures: a complete part is never taken for a broken one."""
    import subprocess
    s, p, ff = local_server(), engine.parts_mod, engine.find_ffmpeg()
    for fps, parts in ((10, [[2, 4]]), (12, [[2, 3]]), (10, [[1.03, 3.07], [5, 5.6]]), (25, [[2.01, 3.99]]), (25, [[1, 2]]),
                       (5, [[1, 3]])):
        name = f"few{fps}.mp4"
        if not os.path.isfile(os.path.join(s["root"], name)):
            subprocess.run([ff, "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc=duration=8:size=64x64:rate={fps}",
                            "-c:v", "libx264", os.path.join(s["root"], name)], creationflags=engine.NO_WINDOW, check=True)
        out = tempfile.mkdtemp(dir=TMP)
        path = p.cut(ff, {"title": "T", "duration": 8, "url": f"{s['url']}/{name}", "vcodec": "avc1", "acodec": "none",
                          "fps": fps}, parts, os.path.join(out, "T"))
        want = sum(b - a for a, b in parts)
        assert abs(p.track_length(ff, path, "v") - want) <= len(parts) / fps + 0.001, (fps, parts, p.track_length(ff, path, "v"))


@check
def parts_short_again_and_again():
    """ffmpeg leaves out some picture or all the sound without a word, every time the same. The site still has it: that
    is an error, not a video that is like that."""
    s, p, ff, out = local_server(), engine.parts_mod, engine.find_ffmpeg(), tempfile.mkdtemp(dir=TMP)
    info = {"title": "T", "duration": 20, "requested_formats": [
        {"url": s["url"] + "/grey.mp4", "vcodec": "avc1", "acodec": "none", "fps": 25},
        {"url": s["url"] + "/tone.m4a", "vcodec": "none", "acodec": "mp4a"}]}
    real = p.run_ffmpeg
    # Six of the ten seconds of picture. One second less, near the end of the video. No sound at all, also when the
    # site didn't say whether there is any.
    unsaid = {"title": "T", "duration": 20, "url": s["url"] + "/both.mp4", "fps": 25}
    for less, info, part in ((6, info, [2, 12]), (9, info, [9.5, 19.5]), ("sound", info, [2, 12]),
                             ("sound", unsaid, [2, 12])):
        def run_ffmpeg(cmd, on_time=None):
            if ".temp.1.mov" in cmd[-1]:
                cmd = [*cmd[:-1], "-an", cmd[-1]] if less == "sound" else [
                    f"trim=end={less}," + x.partition(",")[2] if str(x).startswith("trim=") else x for x in cmd]
            return real(cmd, on_time)
        p.run_ffmpeg = run_ffmpeg
        try:
            p.cut(ff, info, [part], os.path.join(out, "T"))
            raise AssertionError(f"reported as finished: {less}")
        except p.CutError as e:
            assert "Network" in str(e) and os.listdir(out) == [], (e, os.listdir(out))
        finally:
            p.run_ffmpeg = real


@check
def parts_where_the_source_ends():
    """Asking the site for what is missing: the very last picture counts, the end itself doesn't."""
    s, p, ff = local_server(), engine.parts_mod, engine.find_ffmpeg()

    def goes_on(name, kind, start, end):
        return p._goes_on(ff, ["-rw_timeout", "30000000", "-i", f"{s['url']}/{name}"], kind, start, end)
    assert goes_on("grey.mp4", "v", 19.96, 20.5) and goes_on("grey.mp4", "v", 3, 3.5)
    assert not goes_on("grey.mp4", "v", 20, 20.5) and not goes_on("grey.mp4", "a", 3, 4)
    assert goes_on("tone.m4a", "a", 19, 19.5) and not goes_on("tone.m4a", "a", 20, 21)
    assert goes_on("nowhere.mp4", "v", 3, 4), "it couldn't be found out"


@check
def parts_with_a_hole():
    """One piece of an HLS stream can't be fetched. ffmpeg leaves it out without a word, and the end is there: still an
    error. An answer that broke off and went on is none."""
    import urllib.error
    import urllib.request
    s, p, ff = local_server(), engine.parts_mod, engine.find_ffmpeg()
    with open(os.path.join(s["root"], "hls", "v.m3u8"), encoding="utf-8") as f:
        pieces = [x.strip() for x in f if x.strip() and not x.startswith("#")]

    def open_url(url, headers, bad=pieces[1]):
        if url.endswith(bad):
            raise urllib.error.HTTPError(url, 404, "gone", None, None)
        return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=20)
    info = {"title": "T", "duration": 8, "url": s["url"] + "/hls/v.m3u8", "vcodec": "avc1", "acodec": "mp4a", "fps": 25,
            "protocol": "m3u8_native"}
    out = tempfile.mkdtemp(dir=TMP)
    try:
        p.cut(ff, info, [[0.5, 7]], os.path.join(out, "T"), open_url=open_url)
        raise AssertionError("reported as finished")
    except p.CutError as e:
        assert os.listdir(out) == [], (e, os.listdir(out))
    path = p.cut(ff, info, [[0.5, 7]], os.path.join(out, "T"), open_url=lambda u, h: open_url(u, h, "none"))
    assert len(frames_of(path)) in (162, 163), len(frames_of(path))
    # The piece after the part is gone: ffmpeg asks for it, but nothing of it is needed.
    with open(os.path.join(s["root"], "hls", "v.m3u8"), encoding="utf-8") as f:
        first = float(next(x for x in f if x.startswith("#EXTINF")).split(":")[1].split(",")[0])
    asked = []
    path = p.cut(ff, info, [[0.5, first - 0.1]], os.path.join(out, "N"),
                 open_url=lambda u, h: (asked.append(u), open_url(u, h))[1])
    assert any(u.endswith(pieces[1]) for u in asked) and frames_of(path), "the next piece wasn't even asked for"

    broke = []

    def breaks_off(url, headers):
        r = open_url(url, headers, "none")
        if not broke:
            broke.append(url)
            read, left = r.read, [1500]

            def some(n):
                got = read(min(n, left[0]))
                left[0] -= len(got)
                return got
            r.read = some
        return r
    path = p.cut(ff, {**info, "url": s["url"] + "/both.mp4", "protocol": "http", "duration": 20,
                      "http_headers": {"Cookie": "x"}}, [[2, 4]], os.path.join(out, "U"), open_url=breaks_off)
    assert broke and len(frames_of(path)) == 50, len(frames_of(path))


@check
def relay_keeps_the_sign_in_home():
    """An HLS playlist leads to another site: the sign-in given for the first one isn't sent there. And an answer that
    breaks off is noticed."""
    import email.message
    import io
    import re
    import urllib.request
    asked = {}

    def open_url(url, headers):
        asked[url] = {k.lower() for k in headers}
        r = io.BytesIO(b"#EXTM3U\n#EXT-X-KEY:METHOD=AES-128,URI=\"https://b.example/key\"\n#EXTINF:2,\nown.ts\n"
                       b"#EXTINF:2,\nhttps://b.example/other.ts\n" if url.endswith("m3u8") else b"0123456789")
        r.url, r.status, r.headers = url, 200, email.message.Message()
        if url.endswith("other.ts"):
            r.headers["Content-Length"] = "100"
        return r
    server = engine.parts_mod.ahead.Server()
    web = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        first = server.relay("https://a.example/v.m3u8", {"Cookie": "c", "Authorization": "a", "X-Own": "x"}, open_url)
        text = web.open(first, timeout=10).read().decode()
        for local in re.findall(r"http://[^\s\"]+", text):
            try:
                web.open(local, timeout=10).read()
            except Exception:  # noqa: BLE001 - the one that breaks off
                pass
        assert server.broken() == 502 and server.broken() == 0
    finally:
        server.close()
    secret = {"cookie", "authorization"}
    assert secret <= asked["https://a.example/v.m3u8"] and secret <= asked["https://a.example/own.ts"], asked
    for url in ("https://b.example/key", "https://b.example/other.ts"):
        assert "x-own" in asked[url] and not secret & asked[url], (url, asked[url])


@check
def parts_odd_size():
    """A video with an odd width and height can be cut too."""
    s = local_server()
    out = tempfile.mkdtemp(dir=TMP)
    ev, _ = run_helper(s["url"] + "/odd.mp4", Options(out_dir=out, parts=[[1, 2], [3, 4.4]], tag=engine.new_tag()))
    assert ev[-1]["status"] == "done", ev[-1]
    import subprocess
    said = subprocess.run([engine.find_ffmpeg(), "-i", ev[-1]["filepath"]], capture_output=True,
                          creationflags=engine.NO_WINDOW).stderr.decode()
    assert "320x180" in said, said


@check
def parts_video_got_shorter():
    """The video is shorter now than the part that was chosen: an error that says so. Rounding is fine."""
    ev, out = run_info(two_streams(), parts=[[2, 4], [15, 23]])
    assert ev[-1]["status"] == "error" and "now 0:20 long" in ev[-1]["detail"] and os.listdir(out) == [], ev[-1]
    ev, out = run_info(two_streams(), parts=[[17, 20.8]])
    assert ev[-1]["status"] == "done" and len(frames_of(ev[-1]["filepath"])) == 75, ev[-1]


@check
def parts_cookies_scoped():
    from yt_dlp.cookies import YoutubeDLCookieJar
    from http.cookiejar import Cookie
    jar = YoutubeDLCookieJar()
    for name, domain in (("tt_chain_token", ".tiktok.com"), ("sessionid", ".tiktok.com"), ("other", ".example.org")):
        jar.set_cookie(Cookie(0, name, "v", None, False, domain, True, True, "/", True, False, None, False, None,
                              None, {}))
    all_, few = (engine.parts_mod.cookies(jar, "https://v16.tiktok.com/x", only=o) for o in ((), ("tt_chain_token",)))
    assert "sessionid=v; path=/; domain=.tiktok.com;" in all_ and "other" not in all_, all_
    assert "tt_chain_token" in few and "sessionid" not in few, few
    assert engine.parts_mod.cookies(jar, "https://nothing.test/") is None
    args = engine.parts_mod.input_args({"url": "https://v16.tiktok.com/x", "http_headers": {"A": "b", "Cookie": "c=d"}})
    assert "-cookies" not in args and "c=d" not in str(args) and "A: b" in str(args), args


@check
def parts_cookies_hidden():
    """A stream that needs a sign-in is cut (also from an HLS playlist), and no program is started with the cookie."""
    import urllib.request
    s, p, ff = local_server(), engine.parts_mod, engine.find_ffmpeg()
    base = s["url"] + "/secret"

    def open_url(url, headers):
        return urllib.request.urlopen(urllib.request.Request(url, headers={**headers, "Cookie": "sid=1"}), timeout=20)
    seen, real = [], p.run_ffmpeg

    def run_ffmpeg(cmd, on_time=None):
        seen.append(cmd)
        return real(cmd, on_time)
    p.run_ffmpeg = run_ffmpeg
    try:
        for fmts in ([{"url": base + "/grey.mp4", "vcodec": "avc1", "acodec": "none", "fps": 25},
                      {"url": base + "/tone.m4a", "vcodec": "none", "acodec": "mp4a"}],
                     [{"url": base + "/hls/v.m3u8", "vcodec": "avc1", "acodec": "mp4a", "protocol": "m3u8_native",
                       "fps": 25}]):
            out = tempfile.mkdtemp(dir=TMP)
            info = {"title": "T", "duration": 8, "requested_formats": fmts}
            path = p.cut(ff, info, [[1, 2], [5, 7.2]], os.path.join(out, "T"), open_url=open_url,
                         cookie_for=lambda u: "sid=1; path=/; domain=127.0.0.1;\r\n")
            assert len(frames_of(path)) == 80, (fmts, len(frames_of(path)))
            assert abs(p.track_length(ff, path, "a") - 3.2) < 0.1, p.track_length(ff, path, "a")
            assert not [c for c in seen if "sid=1" in str(c)], seen
            try:  # refused by the site: said as before
                p.cut(ff, info, [[1, 2]], os.path.join(out, "T2"), cookie_for=lambda u: "x",
                      open_url=lambda u, h: urllib.request.urlopen(urllib.request.Request(u, headers=h)))
                raise AssertionError("no error")
            except p.CutError as e:
                assert "refused" in str(e) or "m3u8" in str(fmts), e
    finally:
        p.run_ffmpeg = real
    # The small pictures of the timeline, read by the window itself.
    started, start = [], p.winjob.start
    p.winjob.start = lambda cmd, **k: started.append(cmd) or start(cmd, **k)
    ready = threading.Event()
    try:
        f = p.Frames({"duration": 20, "small_stream": {
            "url": base + "/grey.mp4", "http_headers": {}, "w": 64, "h": 64,
            "cookie": "sid=1; path=/; domain=127.0.0.1;\r\n"}}, None, ff, ready.set)
        assert ready.wait(30) and f.at(6) is not None and started and "sid=1" not in str(started), started
    finally:
        p.winjob.start = start


@check
def parts_connection_lost():
    """A connection that breaks off must be an error, never a file that is too short."""
    s = local_server()
    out = tempfile.mkdtemp(dir=TMP)
    info = {"title": "T", "duration": 20, "vcodec": "avc1", "acodec": "mp4a", "url": s["url"] + "/dying/both.mp4"}
    try:
        engine.parts_mod.cut(engine.find_ffmpeg(), info, [[1, 19]], os.path.join(out, "T"))
        raise AssertionError(f"reported as finished: {os.listdir(out)}")
    except engine.parts_mod.CutError as e:
        assert "Network" in str(e), e
    assert os.listdir(out) == [], os.listdir(out)


@check
def helper_parts():
    """The real path (helper process, yt-dlp): video, then sound only, then a part past the end."""
    s = local_server()
    out = tempfile.mkdtemp(dir=TMP)
    ev, _ = run_helper(s["url"] + "/both.mp4", Options(out_dir=out, parts=[[2, 4], [12, 13]]))
    assert ev[-1]["status"] == "done", ev[-1]
    assert os.listdir(out) == ["both - 2 parts.mp4"], os.listdir(out)
    assert ev[-1]["filepath"] == os.path.join(out, "both - 2 parts.mp4"), ev[-1]
    assert frames_of(ev[-1]["filepath"]) == list(range(50, 100)) + list(range(100, 125))
    ev, _ = run_helper(s["url"] + "/both.mp4", Options(out_dir=out, parts=[[2, 4], [12, 13]]))
    assert sorted(os.listdir(out)) == ["both - 2 parts (2).mp4", "both - 2 parts.mp4"], os.listdir(out)
    for fmt in engine.AUDIO_FORMATS:
        ev, _ = run_helper(s["url"] + "/both.mp4", Options(out_dir=out, parts=[[2, 4], [12, 13]], mode="audio",
                                                           audio_format=fmt))
        name = os.path.join(out, f"both - 2 parts.{fmt}")
        assert ev[-1]["status"] == "done" and os.path.isfile(name), (ev[-1], os.listdir(out))
        assert [tone_at(name, x) for x in (0.4, 1.4, 2.4)] == [2, 3, 12], fmt


@check
def helper_parts_subtitles():
    """Subtitles found and converted by yt-dlp itself, cut to the parts, next to the video under its name."""
    s = local_server()
    with open(os.path.join(s["root"], "en.vtt"), "w", encoding="utf-8") as f:
        f.write("WEBVTT\n\n00:00:01.000 --> 00:00:01.900\nbefore\n\n00:00:03.000 --> 00:00:03.500\nfirst\n\n"
                "00:00:12.200 --> 00:00:12.700\nsecond\n\n00:00:15.000 --> 00:00:16.000\nafter\n")
    with open(os.path.join(s["root"], "page.html"), "w", encoding="utf-8") as f:
        f.write('<html><head><title>Talk</title></head><body><video><source src="/both.mp4" type="video/mp4">'
                '<track kind="subtitles" srclang="en" src="/en.vtt"></video></body></html>')
    out = tempfile.mkdtemp(dir=TMP)
    ev, _ = run_helper(s["url"] + "/page.html", Options(out_dir=out, parts=[[2, 4], [12, 13]], subtitles=True,
                                                        sub_langs=["en"]))
    assert ev[-1]["status"] == "done", ev[-1]
    files = sorted(os.listdir(out))
    assert len(files) == 2 and files[0].endswith("2 parts.en.srt") and files[1].endswith("2 parts.mp4"), files
    text = open(os.path.join(out, files[0]), encoding="utf-8").read()
    assert "00:00:01,000 --> 00:00:01,500\nfirst" in text and "00:00:02,200 --> 00:00:02,700\nsecond" in text \
        and "before" not in text and "after" not in text, text


@check
def parts_bad_subtitles():
    """Subtitles that can't be converted: the video is still finished, says so, and leaves nothing else."""
    from yt_dlp.postprocessor.ffmpeg import FFmpegSubtitlesConvertorPP as Conv
    from yt_dlp.utils import PostProcessingError
    s = local_server()
    with open(os.path.join(s["root"], "ok.vtt"), "w") as f:
        f.write("WEBVTT\n\n00:00:03.000 --> 00:00:03.500\nfirst\n")
    with open(os.path.join(s["root"], "bad.html"), "w", encoding="utf-8") as f:
        f.write('<html><head><title>Talk</title></head><body><video><source src="/both.mp4" type="video/mp4">'
                '<track kind="subtitles" srclang="en" src="/ok.vtt"></video></body></html>')
    out = tempfile.mkdtemp(dir=TMP)

    def broken(self, info):
        raise PostProcessingError("conversion failed")
    real, Conv.run, ev = Conv.run, broken, []
    try:
        engine.run_job(Job(1, s["url"] + "/bad.html", Options(out_dir=out, parts=[[2, 4]], subtitles=True,
                                                              sub_langs=["en"]), cancel=threading.Event()),
                       lambda **k: ev.append(k))
    finally:
        Conv.run = real
    assert ev[-1]["status"] == "done" and "English couldn't" in ev[-1]["note"], ev[-1]
    assert len(os.listdir(out)) == 1 and os.listdir(out)[0].endswith("0m04s.mp4"), os.listdir(out)


@check
def parts_helper_dies():
    """The helper itself crashes while cutting: an error, and its pieces are gone."""
    s = local_server()
    out = tempfile.mkdtemp(dir=TMP)
    proc = engine.JobProcess(Job(1, s["url"] + "/slow/long.mp4", Options(out_dir=out, parts=[[5, 1190]]),
                                 cancel=threading.Event()))
    ev = []
    t = threading.Thread(target=proc.run, args=(lambda **k: ev.append(k),))
    t.start()
    end = time.monotonic() + 30
    while time.monotonic() < end and not any(".temp." in f for f in os.listdir(out)):
        time.sleep(0.05)
    assert os.listdir(out), "nothing to leave behind"
    engine.kill_tree(proc.proc)  # not through stop(): as if it had crashed
    t.join(30)
    assert ev[-1]["status"] == "error" and os.listdir(out) == [], (ev[-1], os.listdir(out))


@check
def tidy_name_taken_late():
    """Another download takes the free name between the look and the rename: the next number is used."""
    d = tempfile.mkdtemp(dir=TMP)
    path = os.path.join(d, "T [x].mp4")
    open(path, "w").close()
    real = os.rename

    def rename(a, b):
        if b.endswith("T.mp4") and not os.path.exists(b):
            open(b, "w").close()
        return real(a, b)
    os.rename = rename
    try:
        pp = engine.TidyNamePP()
        pp.run({"filepath": path, "id": "x"})
    finally:
        os.rename = real
    assert sorted(os.listdir(d)) == ["T (2).mp4", "T.mp4"] and pp.final == [os.path.join(d, "T (2).mp4")], pp.final


def holds(path) -> bytes:
    with open(path, "rb") as f:
        return f.read()


@check
def finished_video_without_its_name():
    """Another program holds on to the finished video, so it can't get its final name: it stays under the one it has,
    whole, and the row leads to it."""
    import website
    real, wait, refused = os.rename, engine.CLEANUP_WAIT, []

    def rename(a, b):
        if a.endswith(".mp4") and "[" not in os.path.basename(b):
            refused.append(b)
            raise PermissionError(13, "The process cannot access the file because it is being used by another process")
        return real(a, b)
    os.rename, engine.CLEANUP_WAIT = rename, 0.5
    try:
        ev, out = run_info(two_streams())
    finally:
        os.rename, engine.CLEANUP_WAIT = real, wait
    assert refused, "nothing was renamed"
    name = f"T - 1080p [abc {TAG}].mp4"
    assert os.listdir(out) == [name], f"the row says {ev[-1]['status']}; in the folder: {os.listdir(out)}"
    assert ev[-1]["status"] == "done" and ev[-1]["filepath"] == os.path.join(out, name), ev[-1]
    got = website.what_is_in(ev[-1]["filepath"], engine.find_ffmpeg())
    assert abs(got["picture"] - 20) < 0.5 and abs(got["sound"] - 20) < 0.5, got


@check
def subtitles_name_taken_late():
    """Somebody else's subtitle file gets that name just before ours does: theirs stays, ours keeps its longer name."""
    d = tempfile.mkdtemp(dir=TMP)
    ours, theirs = os.path.join(d, f"T [x {TAG}].en.srt"), os.path.join(d, "T.en.srt")
    video_ = os.path.join(d, f"T [x {TAG}].mp4")
    for path, text in ((video_, b"the video"), (ours, b"ours")):
        with open(path, "wb") as f:
            f.write(text)

    def announce(moves, info):  # the names were free a moment ago
        with open(theirs, "wb") as f:
            f.write(b"somebody else's")
    pp = engine.TidyNamePP(tag=TAG, announce=announce)
    _, info = pp.run({"filepath": video_, "id": "x", "requested_subtitles": {"en": {"filepath": ours}}})
    assert holds(theirs) == b"somebody else's", "somebody else's subtitles were replaced"
    assert holds(ours) == b"ours" and holds(os.path.join(d, "T.mp4")) == b"the video", os.listdir(d)
    assert pp.left == [ours] and info["requested_subtitles"]["en"]["filepath"] == ours, (pp.left, info)


@check
def stopped_while_the_name_was_taken():
    """Stopped just before the rename, while another video has that name by now: this one isn't finished, and the
    other one isn't taken for it."""
    for how in ("pause", "cancel"):
        out = tempfile.mkdtemp(dir=TMP)
        ours, theirs = os.path.join(out, f"T [x {TAG}].mp4"), os.path.join(out, "T.mp4")
        for path, text in ((ours, b"ours"), (theirs, b"another video")):
            with open(path, "wb") as f:
                f.write(text)
        end = {"status": "done", "progress": 1.0, "detail": "Done · 1080p", "filepath": theirs, "size": "1 B"}
        proc, cmd = scripted([{"moves": [[ours, theirs]], "ending": end}], out_dir=out)
        real, engine.child_cmd = engine.child_cmd, cmd
        ev = []

        def emit(**k):
            ev.append(k)
            if k.get("detail") == "now":
                if how == "cancel":
                    proc.job.cancel.set()
                threading.Thread(target=proc.stop, args=(how == "pause",), daemon=True).start()
        try:
            proc.run(emit)
        finally:
            engine.child_cmd = real
        assert ev[-1]["status"] == {"pause": "paused", "cancel": "cancelled"}[how] and proc.finished is None, \
            f"{how}: the other video was taken for this one: {ev[-1]}"
        assert holds(theirs) == b"another video", "the other video was changed"
        assert os.path.exists(ours) == (how == "pause"), os.listdir(out)


@check
def helper_parts_side_by_side():
    """The same part twice at the same time: two whole files, neither touches the other's pieces."""
    s = local_server()
    out = tempfile.mkdtemp(dir=TMP)
    got = [None, None]

    def go(i):
        got[i] = run_helper(s["url"] + "/both.mp4", Options(out_dir=out, parts=[[2, 12]]))[0][-1]
    ts = [threading.Thread(target=go, args=(i,)) for i in (0, 1)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert [g["status"] for g in got] == ["done", "done"], got
    assert len(os.listdir(out)) == 2 and all(len(frames_of(os.path.join(out, f))) == 250 for f in os.listdir(out))
    # past the end, and together with a playlist: an error, never another file
    for o in (Options(out_dir=out, parts=[[2, 4], [25, 30]]), Options(out_dir=out, parts=[[2, 4]], playlist=True)):
        if o.playlist:
            ev = run_helper(s["url"] + "/both.mp4", o)[0]
            assert ev[-1]["status"] == "error", ev[-1]
    assert len(os.listdir(out)) == 2, os.listdir(out)
    try:
        engine.cut_parts(Options(parts=[[2, 4], [25, 30]]), {"duration": 20}, None, None, None)
        raise AssertionError("a part past the end")
    except engine.parts_mod.CutError as e:
        assert "past the end" in str(e)


@check
def cleanup_owned():
    """Cancel removes everything with the job's own code, and nothing that only looks like it."""
    d = tempfile.mkdtemp(dir=TMP)
    mine = "T - 0m02s to 0m04s [x p0123456789ab]"
    keep = ["T - 0m02s to 0m04s.mp4", "T [x].mp4", "T [x].temp.mp4", "T - 0m02s to 0m04s [x pffffffffffff].temp.1.mov"]
    for f in [mine + e for e in (".mp4", ".temp.1.mov", ".en.srt", ".en.vtt")] + keep:
        open(os.path.join(d, f), "w").close()
    engine.cleanup_tag([d], "p0123456789ab")
    assert sorted(os.listdir(d)) == sorted(keep), os.listdir(d)


@check
def helper_cancel_parts():
    """Cancel while cutting: ffmpeg ends and nothing is left behind."""
    s = local_server()
    out = tempfile.mkdtemp(dir=TMP)
    seen = {}

    def stop_when(e, p):
        if e.get("status") == "downloading" and not seen:
            end = time.monotonic() + 10
            while time.monotonic() < end and not any(".temp." in f for f in os.listdir(out)):
                time.sleep(0.05)
            seen.update(procs.tree(p.proc.pid))
            return True
        return False
    ev, _ = run_helper(s["url"] + "/slow/long.mp4", Options(out_dir=out, parts=[[5, 1190]]), stop_when=stop_when)
    assert ev[-1]["status"] == "cancelled", ev[-1]
    assert any("ffmpeg" in exe for exe in seen.values()), f"no ffmpeg to stop: {seen}"
    assert not procs.still_running(seen), procs.still_running(seen)
    assert os.listdir(out) == [], os.listdir(out)


@check
def timeline_pictures():
    """The frame shown for a time is the right one on the right sheet, and a sheet that fails is just missing."""
    import io
    from PIL import Image
    p = engine.parts_mod

    def sheet(n, rows=2):  # 2x2 frames of 160x90; frame k is grey 10*k
        im = Image.new("L", (320, 90 * rows))
        for c in range(2 * rows):
            im.paste(10 * (n * 4 + c), (c % 2 * 160, c // 2 * 90, c % 2 * 160 + 160, c // 2 * 90 + 90))
        b = io.BytesIO()
        im.save(b, "PNG")
        return b.getvalue()

    def fmt(w, h, n):
        return {"ext": "mhtml", "width": w, "height": h, "columns": 2, "rows": 2, "fps": 0.5,
                "fragments": [{"url": f"https://i.example/{w}/{i}"} for i in range(n)]}
    boards = p.storyboards({"formats": [fmt(48, 27, 1), fmt(160, 90, 3), fmt(320, 180, 9)]})
    assert boards["strip"]["w"] == 160 and boards["large"]["w"] == 320
    asked = []

    def fetch(url):
        asked.append(url)
        n = int(url.rsplit("/", 1)[1])
        if "/320/" in url:
            raise OSError("gone")
        return sheet(n, rows=1 if n == 2 else 2)
    ready = threading.Event()
    f = p.Frames({"storyboard": boards, "duration": 20}, fetch, None, ready.set)

    def grey(sec, **k):
        end = time.monotonic() + 5
        while time.monotonic() < end:
            im = f.at(sec, **k)
            if im is not None:
                return im.getpixel((80, 45))[0]
            time.sleep(0.02)
    assert [grey(t) for t in (0, 3, 9, 17, 19.9)] == [0, 10, 40, 80, 90], "one frame every 2 seconds"
    assert ready.is_set() and len(set(asked)) == len(asked) == 3, asked
    assert grey(9, large=True) == 40, "no large picture: the small one is used"
    f.close()
    # Of a long video only the last used sheets stay in memory; an older one is loaded again.
    f = p.Frames({"storyboard": boards, "duration": 20}, fetch, None, ready.set)
    f.KEEP = {"large": 1, "strip": 2}
    asked.clear()
    assert [grey(t) for t in (0, 9, 0, 17, 0)] == [0, 40, 0, 80, 0]
    assert len(f._sheets) == 2 and len(asked) == 3, (list(f._sheets), asked)
    assert grey(9) == 40 and len(asked) == 4, asked
    f.close()
    assert not p.Frames({"duration": 20}, fetch, None, ready.set).possible
    # A video without ready-made pictures: read from its small stream.
    s = local_server()
    small = p.small_stream({"duration": 20, "formats": [
        {"url": s["url"] + "/grey.mp4", "vcodec": "avc1", "filesize": 9e6, "width": 64, "height": 64},
        {"url": s["url"] + "/big.mp4", "vcodec": "avc1", "filesize": 9e7}]}, lambda u: None)
    assert small and small["url"].endswith("/grey.mp4")
    ready.clear()
    f = p.Frames({"small_stream": small, "duration": 20}, fetch, engine.find_ffmpeg(), ready.set)
    assert f.possible and ready.wait(20)
    a, b = f.at(0.1).getpixel((160, 90))[0], f.at(6).getpixel((160, 90))[0]
    assert a < 30 < 120 < b, (a, b)
    f.close()


@check
def helper_cancel_late_step():
    """Cancel ends ffmpeg first; the helper may still report its next step before it ends too."""
    import json

    out = tempfile.mkdtemp(dir=TMP)
    src = os.path.join(out, f"Song [abc {TAG}].webm")
    touch(src, os.path.join(out, f"Song [abc {TAG}].mp3"))
    lines = [json.dumps(x) for x in ({"file": src, "status": "downloading"},
                                     {"status": "processing", "stage": "ExtractAudio"},
                                     {"status": "processing", "stage": "Metadata", "detail": "late"})]
    code = f"import time\nfor x in {lines!r}: print(x, flush=True)\ntime.sleep(60)"
    real = engine.child_cmd
    engine.child_cmd = lambda: [sys.executable, "-c", code]
    try:
        proc = engine.JobProcess(Job(1, "https://youtu.be/x", Options(out_dir=out, mode="audio", tag=TAG),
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


def scripted(lines, then="", **opt):
    """A JobProcess whose helper is a small script: it prints `lines` (dicts), then runs `then`, then waits."""
    import json
    code = (f"import os, time\nfor x in {[json.dumps(x) for x in lines]!r}: print(x, flush=True)\n{then}\n"
            "print('{\"status\": \"processing\", \"detail\": \"now\"}', flush=True)\ntime.sleep(60)")
    return engine.JobProcess(Job(1, "https://youtu.be/x", Options(tag=TAG, **opt), cancel=threading.Event())), \
        lambda: [sys.executable, "-c", code]


@check
def stopped_at_the_rename():
    """Stopped between the file getting its final name and the helper saying so: it is finished, with its subtitles.
    Stopped just before: it isn't, and nothing is lost."""
    for renamed in (True, False):
        for how in ("pause", "stop", "cancel"):
            out = tempfile.mkdtemp(dir=TMP)
            stem = os.path.join(out, f"T [x {TAG}]")
            moves = [[stem + ".mp4", os.path.join(out, "T.mp4")], [stem + ".en.srt", os.path.join(out, "T.en.srt")]]
            touch(moves[0][0], moves[1][0], stem + ".f137.mp4.src", os.path.join(out, "T [x].mp4"))
            end = {"status": "done", "progress": 1.0, "detail": "Done · 1080p", "filepath": moves[0][1], "size": "1 B"}
            proc, cmd = scripted([{"moves": moves, "ending": end}],
                                 f"os.rename(*{moves[0]!r})" if renamed else "", out_dir=out)
            real, engine.child_cmd = engine.child_cmd, cmd
            ev = []

            def emit(**k):
                ev.append(k)
                if k.get("detail") == "now":
                    if how == "cancel":
                        proc.job.cancel.set()
                    threading.Thread(target=proc.stop, args=(how == "pause",), daemon=True).start()
            try:
                proc.run(emit)
            finally:
                engine.child_cmd = real
            left = sorted(os.listdir(out))
            if renamed:
                assert ev[-1] == end and proc.finished == end and not proc.paused, (how, ev[-1])
                assert left == ["T [x].mp4", "T.en.srt", "T.mp4"], left
                proc.cleaned = False
                assert proc.cleanup() == [], "a finished file was removed"
            elif how == "pause":
                assert ev[-1]["status"] == "paused" and proc.finished is None and len(left) == 4, (ev[-1], left)
            else:
                assert ev[-1]["status"] == "cancelled" and left == ["T [x].mp4"], (ev[-1], left)


@check
def helper_tells_of_the_rename():
    """The final names are announced before anything is renamed."""
    order, real = [], os.rename

    def ydl(y):
        os.rename = lambda a, b: (order.append([a, b]), real(a, b))[1]
    emit = engine.TidyNamePP.__init__

    def init(self, *a, **k):
        tell = k["announce"]
        emit(self, *a, **{**k, "announce": lambda moves, info: (order.append("told"), tell(moves, info))})
    engine.TidyNamePP.__init__ = init
    try:
        ev, out = run_info(two_streams(), ydl=ydl)
    finally:
        os.rename, engine.TidyNamePP.__init__ = real, emit
    told = next(e for e in ev if "moves" in e)
    move = [os.path.join(out, f"T - 1080p [abc {TAG}].mp4"), os.path.join(out, "T - 1080p.mp4")]
    assert told["moves"] == [move], told
    assert order.index("told") < order.index(move), order
    assert {**ev[-1], "problems": 0} == {**told["ending"], "problems": 0}, (ev[-1], told)


@check
def helpers_end_with_the_app():
    """The app is ended from outside (as in a crash): its helper and that one's ffmpeg end too, also when the app
    itself was started inside a job object. What it starts in the ordinary way (the update installer) goes on."""
    import subprocess
    out = tempfile.mkdtemp(dir=TMP)
    root = os.path.dirname(os.path.abspath(engine.__file__))
    busy = "import subprocess, sys; print(1, flush=True); subprocess.run([sys.argv[1], '-v', 'quiet', '-re', '-f', " \
           "'lavfi', '-i', 'testsrc', '-f', 'null', '-'])"
    code = (f"import sys, time; sys.path.insert(0, {root!r}); import engine\n"
            f"engine.child_cmd = lambda: [sys.executable, '-c', {busy!r}, {engine.find_ffmpeg()!r}]\n"
            "import subprocess\np = engine.start_helper([], stdout=subprocess.PIPE)\n"
            "other = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
            "print(p.pid, p.group is not None, other.pid, flush=True)\ntime.sleep(120)")
    app = engine.winjob.start([sys.executable, "-c", code], stdout=subprocess.PIPE, creationflags=engine.NO_WINDOW,
                              cwd=out)
    pid, grouped, other = app.stdout.readline().split()
    assert grouped == b"True", "Windows refused the job object"
    end = time.monotonic() + 20
    while time.monotonic() < end and not any("ffmpeg" in x for x in procs.tree(int(pid)).values()):
        time.sleep(0.1)
    tree, installer, whole = procs.tree(int(pid)), procs.tree(int(other)), procs.tree(app.pid)
    assert any("ffmpeg" in x for x in tree.values()), tree
    for p, what in whole.items():
        if p not in tree and p not in installer:  # only "the app" itself (python.exe from .venv and the real Python)
            subprocess.run(["taskkill", "/F", "/PID", str(p)], capture_output=True)
    left = procs.still_running(tree, 10)
    for p in left:
        subprocess.run(["taskkill", "/F", "/PID", str(p)], capture_output=True)
    goes_on = procs.still_running(installer, 0)
    app.group.end()  # the outer one: ends "the installer"
    assert not left, f"went on without the app: {left}"
    assert goes_on, "the installer ended with the app"


@check
def stop_says_whether_it_worked():
    import subprocess
    code = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)"
    real_cmd, real_run = engine.child_cmd, engine.subprocess.run
    engine.child_cmd = lambda: [sys.executable, "-c", code]
    seen = {}
    try:
        for refused in (False, True):  # taskkill refuses: the job object still ends everything
            p = engine.start_helper([], stdout=subprocess.DEVNULL)
            end = time.monotonic() + 15
            while len(seen.setdefault(refused, {})) < 3 and time.monotonic() < end:
                seen[refused] = procs.tree(p.pid)
                time.sleep(0.1)
            if refused:
                engine.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a, 1)
            assert engine.kill_tree(p) is True and not procs.still_running(seen[refused]), refused
            assert engine.kill_tree(p) is True, "stopped already"
        engine.subprocess.run = lambda *a, **k: subprocess.CompletedProcess(a, 1)
        p = real_popen = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])  # no job object
        assert engine.kill_tree(p) is False and p.poll() is not None, "its children may still be there"
    finally:
        engine.child_cmd, engine.subprocess.run = real_cmd, real_run
    assert engine.JobProcess(Job(1, "https://youtu.be/x", Options())).stop() is True


@check
def nothing_escapes_the_group():
    """However slowly the job object is made, what the helper starts in its first moments belongs to it."""
    import subprocess
    code = "import subprocess, sys, time; subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); time.sleep(60)"
    real, real_cmd = engine.winjob.Group.__init__, engine.child_cmd
    engine.child_cmd = lambda: [sys.executable, "-c", code]

    def slow(self, proc):
        self._h = None
        time.sleep(1.5)
        real(self, proc)
    engine.winjob.Group.__init__ = slow
    try:
        p = engine.start_helper([], stdout=subprocess.DEVNULL)
        end, tree = time.monotonic() + 20, {}
        while len(tree) < 3 and time.monotonic() < end:
            tree = procs.tree(p.pid)
            time.sleep(0.1)
        p.group.end()
        left = procs.still_running(tree, 5)
        for x in left:
            subprocess.run(["taskkill", "/F", "/PID", str(x)], capture_output=True)
        assert len(tree) >= 3 and not left, (tree, left)
    finally:
        engine.winjob.Group.__init__, engine.child_cmd = real, real_cmd


@check
def start_that_fails():
    """Something goes wrong between making a helper and letting it run: it isn't left behind, waiting for ever."""
    import subprocess
    made, w = [], engine.winjob
    popen, resume, init = subprocess.Popen, w._nt, w.Group.__init__

    def make(*a, **k):
        made.append(popen(*a, **k))
        return made[-1]

    class Refuses:
        NtResumeProcess = staticmethod(lambda h: -1)

    def stopped(self, proc):
        self._h = None
        raise KeyboardInterrupt
    subprocess.Popen = make
    try:
        for change in ("resume", "group"):
            if change == "resume":
                w._nt = Refuses
            else:
                w._nt, w.Group.__init__ = resume, stopped
            try:
                w.start([sys.executable, "-c", "import time; time.sleep(60)"])
                raise AssertionError("not reached")
            except (OSError, KeyboardInterrupt):
                pass
            assert made[-1].returncode is not None, f"{change}: it is still there"
    finally:
        subprocess.Popen, w._nt, w.Group.__init__ = popen, resume, init
        for x in made:
            x.kill()

    def refused(self, proc):
        self._h = None
        raise OSError("no")
    w.Group.__init__ = refused
    try:
        p = w.start([sys.executable, "-c", "pass"])
        assert p.group is None and p.wait(20) == 0, "it runs without one, and says so"
        ran = os.path.join(TMP, "it ran")
        try:
            w.start([sys.executable, "-c", f"open({ran!r}, 'w')"], grouped=True)
            raise AssertionError("not reached")
        except OSError:
            assert not os.path.exists(ran)
    finally:
        w.Group.__init__ = init


@check
def stop_that_fails():
    """Windows can't end everything a helper started: the row never says that it was cancelled or paused, and the
    files that may still be written to stay."""
    for pause in (False, True):
        out = tempfile.mkdtemp(dir=TMP)
        mine = os.path.join(out, f"T [x {TAG}].f137.mp4.part")
        touch(mine)
        proc, cmd = scripted([], out_dir=out)
        real, real_cmd, engine.child_cmd = engine.kill_tree, engine.child_cmd, cmd
        engine.kill_tree = lambda p: real(p) and False
        ev = []

        def emit(**k):
            ev.append(k)
            if k.get("detail") == "now":
                threading.Thread(target=proc.stop, args=(pause,), daemon=True).start()
        try:
            proc.run(emit)
        finally:
            engine.kill_tree, engine.child_cmd = real, real_cmd
        assert ev[-1]["status"] == "error" and "couldn't be stopped" in ev[-1]["detail"], ev[-1]
        assert os.path.isfile(mine) and proc.cleanup() == [mine], os.listdir(out)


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
    assert (named or items == [("", appinfo.GENERAL)]) and all(t for _n, t in items), items  # (a fix-only version)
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
    # A damaged settings file must not keep the app from opening.
    for bad in ("\u00b2", "1.\u00b2.0", "1" * 5000 + ".0.0", "9" * 30, "x"):
        assert s({"tour_seen": True, "last_version_seen": bad}, True, "1.6.0") == "whats_new", bad[:20]
        assert not appinfo.looks_like_version(bad) and appinfo.is_newer("1.6.0", bad), bad[:20]
        appinfo.changes_between("## 1.6.0 (x)\n- **A:** b\n", bad, "1.6.0")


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


@check
def installer_checked():
    """The installer must have the size and checksum GitHub gives (older releases: the size, or nothing)."""
    import hashlib
    import pathlib

    import appinfo

    repo = "alistotleLB/YT-Downloader"
    setup = f"https://github.com/{repo}/releases/download/v1.6.0/YT-Downloader-Setup.exe"
    good_sum = "sha256:" + "ab" * 32
    data = {"tag_name": "v1.6.0", "assets": [{"name": "YT-Downloader-Setup.exe", "browser_download_url": setup,
                                             "digest": good_sum.upper(), "size": 123}]}
    r = appinfo.parse_release(data, repo)
    assert (r["digest"], r["size"], r["tag"]) == (good_sum, 123, "v1.6.0"), r
    del data["assets"][0]["digest"], data["assets"][0]["size"]
    r = appinfo.parse_release(data, repo)
    assert r["digest"] is None and r["size"] is None and r["setup_url"] == setup, r

    d = tempfile.mkdtemp(dir=TMP)
    body = b"MZ" + b"\0" * 1_200_000
    src = os.path.join(d, "src.exe")
    with open(src, "wb") as f:
        f.write(body)
    url, out = pathlib.Path(src).as_uri(), os.path.join(d, "got.exe")
    real = "sha256:" + hashlib.sha256(body).hexdigest()
    for wrong in ({"digest": good_sum}, {"size": len(body) + 1}, {"digest": real, "size": 5}):
        try:
            appinfo.download_file(url, out, **wrong)
            raise AssertionError(f"accepted with {wrong}")
        except appinfo.Damaged:
            pass
        assert os.listdir(d) == ["src.exe"], ("a damaged download is left behind", os.listdir(d))
    appinfo.download_file(url, out, digest=real, size=len(body))
    assert appinfo.verify_installer(out, real, len(body)) and appinfo.verify_installer(out, real)
    assert not appinfo.verify_installer(out, good_sum) and not appinfo.verify_installer(out, real, 7)
    assert not appinfo.verify_installer(out, None, len(body)), "without a checksum nothing is run"

    def refuse(part, dest):
        raise appinfo.Superseded()
    try:  # the caller no longer wants it: nothing is replaced, nothing left behind
        appinfo.download_file(url, os.path.join(d, "late.exe"), digest=real, publish=refuse)
        raise AssertionError("published anyway")
    except appinfo.Superseded:
        pass
    assert sorted(os.listdir(d)) == ["got.exe", "src.exe"], os.listdir(d)
    with open(out, "r+b") as f:  # changed after it was downloaded, same size
        f.seek(5000)
        f.write(b"x")
    assert not appinfo.verify_installer(out, real, len(body))


@check
def old_installers_removed():
    import appinfo

    d = tempfile.mkdtemp(dir=TMP)
    ours = ["YT-Downloader-Setup-1.8.0.exe", "YT-Downloader-Setup-1.8.0.exe.part",
            "YT-Downloader-Setup-1.9.0.exe.0a1b2c.part", "YT-Downloader-Setup-1.9.1.exe",
            "YT-Downloader-Setup-1.9.1.exe.99ffaa.part"]
    others = ["YT-Downloader-Setup.exe", "YT-Downloader-Setup-1.8.0.exe.txt", "My YT-Downloader-Setup-1.8.0.exe",
              "YT-Downloader-Setup-latest.exe", "other.exe", "a.part"]
    for n in ours + others:
        open(os.path.join(d, n), "wb").close()
    appinfo.remove_old_installers(d, appinfo.installer_path(d, "1.9.1"))
    left = sorted(os.listdir(d))
    assert left == sorted(others + ours[3:]), left
    appinfo.remove_old_installers(d)
    assert sorted(os.listdir(d)) == sorted(others), os.listdir(d)
    assert appinfo.remove_old_installers(os.path.join(d, "not there")) == []


@check
def release_tags_and_no_release():
    import io
    import urllib.error
    import urllib.request

    import appinfo

    for tag in ("nightly", "v1.6", "v1.6.0-beta", "1.6.0/../x", "v1.6.0 "):
        try:
            appinfo.parse_release({"tag_name": tag}, "a/b")
            raise AssertionError(f"tag {tag!r} accepted")
        except ValueError:
            pass
    assert appinfo.parse_release({"tag_name": "1.6.0"}, "a/b")["version"] == "1.6.0"

    def answer(code):
        def fake(req, timeout=0):
            raise urllib.error.HTTPError(req.full_url, code, "x", {}, io.BytesIO())
        return fake
    real = urllib.request.urlopen
    try:
        urllib.request.urlopen = answer(404)
        try:
            appinfo.latest_app_release_info("a/b")
            raise AssertionError("no release, yet an answer")
        except appinfo.NoRelease:
            pass
        urllib.request.urlopen = answer(403)  # too many questions: "couldn't check", not "no release"
        try:
            appinfo.latest_app_release_info("a/b")
        except appinfo.NoRelease:
            raise AssertionError("403 taken for no release")
        except urllib.error.HTTPError:
            pass
    finally:
        urllib.request.urlopen = real


@check
def changes_since_installed():
    """What's new lists every version after the user's own; before updating, from the new version's changelog."""
    import io
    import urllib.request

    import appinfo

    general = "- General performance and stability improvements.\n"
    log = ("# Changelog\n\n## 2.0.0 (x)\n- **F:** f.\n" + general
           + "\n## 1.9.2\n" + general
           + "\n## 1.9.1 (x)\n" + "".join(f"- **I{i}:** t{i}.\n" for i in range(7))
           + "\n## 1.9.0\n- **Old:** o.\n## 1.8.0\n- **Older:** o.\n")
    sections, gen = appinfo.changes_between(log, "1.9.0", "2.0.0")
    assert [v for v, _ in sections] == ["2.0.0", "1.9.1"] and gen, sections
    assert sections[0][1] == [("F", "f.")] and len(sections[1][1]) == 5, sections
    assert appinfo.changes_between(log, "1.8.0", "1.9.0") == ([("1.9.0", [("Old", "o.")])], False)
    assert appinfo.changes_between(log, None, "1.9.0") == ([("1.9.0", [("Old", "o.")])], False), "only its own"
    assert appinfo.changes_between(log, "1.9.1", "1.9.2") == ([], True), "a fix-only release still says something"

    asked = []

    def fake(req, timeout=0):
        asked.append(req.full_url)
        return io.BytesIO(log.encode())
    release = {"version": "2.0.0", "tag": "v2.0.0", "notes": [("Note", "n."), ("", general[2:-1])]}
    real = urllib.request.urlopen
    try:
        urllib.request.urlopen = fake
        got = appinfo.release_changes("me/app", release, "1.9.0")
        assert asked == ["https://raw.githubusercontent.com/me/app/v2.0.0/CHANGELOG.md"], asked
        assert [v for v, _ in got[0]] == ["2.0.0", "1.9.1"] and got[1], got
        fallback = ([("2.0.0", [("Note", "n.")])], True)
        urllib.request.urlopen = lambda req, timeout=0: (_ for _ in ()).throw(OSError("offline"))
        assert appinfo.release_changes("me/app", release, "1.9.0") == fallback
        urllib.request.urlopen = lambda req, timeout=0: io.BytesIO(b"## 2.0.0\n- **F:** f.\n" + b"x" * 400_000)
        assert appinfo.release_changes("me/app", release, "1.9.0") == fallback, "too big: the release notes"
        urllib.request.urlopen = lambda req, timeout=0: io.BytesIO(b"<html>not it</html>")
        assert appinfo.release_changes("me/app", release, "1.9.0") == fallback
        assert appinfo.release_changes("me/app", dict(release, notes=[]), "1.9.0") is None
    finally:
        urllib.request.urlopen = real


@check
def setup_problems_found():
    """run.bat's and build_exe.bat's question: is everything in requirements.txt here, pinned versions too?"""
    import appinfo

    root = os.path.dirname(os.path.abspath(engine.__file__))
    assert appinfo.setup_problems(os.path.join(root, "requirements.txt")) == []
    req = os.path.join(tempfile.mkdtemp(dir=TMP), "r.txt")
    with open(req, "w", encoding="utf-8") as f:
        f.write("# x\nyt-dlp[default]\npillow==0.0.1\nno-such-package-here\n")
    found = appinfo.setup_problems(req)
    assert len(found) == 2 and "0.0.1" in found[0] and "no-such-package-here" in found[1], found
    assert [p for p in appinfo.setup_problems(req, pins=False) if "0.0.1" in p] == []
    # deno can look installed while its program is gone.
    with open(req, "w", encoding="utf-8") as f:
        f.write("deno\n")
    prefix, sys.prefix = sys.prefix, tempfile.mkdtemp(dir=TMP)
    try:
        assert appinfo.setup_problems(req) == ["deno.exe is missing"], appinfo.setup_problems(req)
        assert appinfo.setup_problems(req, pins=False) == []
    finally:
        sys.prefix = prefix
    # One lock on .venv at a time.
    venv = os.path.join(tempfile.mkdtemp(dir=TMP), ".venv")
    held = appinfo.lock_setup(venv)
    assert held and appinfo.lock_setup(venv) is None
    appinfo.unlock_setup(held)
    again = appinfo.lock_setup(venv)
    assert again
    appinfo.unlock_setup(again)
    # A lock that can't be had for any other reason is no lock either.
    venv = os.path.join(tempfile.mkdtemp(dir=TMP), ".venv")
    os.mkdir(venv + ".lock")
    assert appinfo.lock_setup(venv) is None


# A small program that stands in for python.exe, py.exe, pythonw.exe, winget.exe, makensis.exe, deno.exe and
# ffmpeg.exe: it writes down what it was asked and answers as the scenario says, so run.bat and build_exe.bat
# can be run whole without installing or building anything.
_STANDIN_CS = r"""
using System;
using System.IO;
class StandIn {
    static string Env(string n) { return Environment.GetEnvironmentVariable(n) ?? ""; }
    static string At(string f) { return Path.Combine(Env("STANDIN_DIR"), f); }
    static bool Has(string f) { return File.Exists(At(f)); }
    static void Set(string f) { File.WriteAllText(At(f), ""); }
    static int Main(string[] a) {
        string me = System.Reflection.Assembly.GetExecutingAssembly().Location;
        string name = Path.GetFileNameWithoutExtension(me).ToLower(), all = string.Join(" ", a);
        bool venv = me.Contains("\\.venv\\");
        File.AppendAllText(At("log.txt"), (venv ? "venv-" : "") + name + " " + all + "\r\n");
        if (name == "pythonw") return 0;
        if (name == "winget") return Env("WINGET_FAILS") == "1" ? 1 : 0;
        if (name == "makensis") { if (all == "/VERSION") Console.Write("v9.99"); return 0; }
        if (name == "ffmpeg") { Console.WriteLine("ffmpeg version 9.9.9-standin"); return 0; }
        if (name == "deno") { Console.WriteLine("deno 9.9.9"); return 0; }
        int i = a.Length > 0 && a[0] == "-3" ? 1 : 0;
        string first = a.Length > i ? a[i] : "";
        bool old = venv ? Env("VENV_OLD") == "1" && !Has("remade") : Env("PY_OLD") == "1";
        if (first == "--version") { Console.WriteLine("Python 3.99"); return 0; }
        if (first == "-c") {
            string code = a.Length > i + 1 ? a[i + 1] : "";
            if (code.Contains("version_info")) return old ? 1 : 0;
            if (code.Contains("platform")) Console.WriteLine("Python 3.99.0 64bit");
            if (code.Contains("yt_dlp.version")) Console.WriteLine("2099.1.1");
            return 0;
        }
        if (first == "-m" && a[i + 1] == "venv") {
            string scripts = Path.Combine(a[a.Length - 1], "Scripts");
            Directory.CreateDirectory(scripts);
            File.Copy(me, Path.Combine(scripts, "python.exe"), true);
            File.Copy(Env("STANDIN_W"), Path.Combine(scripts, "pythonw.exe"), true);
            Set("remade");
            return 0;
        }
        if (first == "-m" && a[i + 1] == "ensurepip") { File.Delete(At("nopip")); return 0; }
        if (first == "-m" && a[i + 1] == "pip") {
            if (Has("nopip")) return 1;
            if (all.Contains(" list ")) { Console.WriteLine("pyinstaller==6.22.3"); return 0; }
            if (Has("slow")) System.Threading.Thread.Sleep(4000);
            if (Env("PIP_FAILS") == "1") return 1;
            // A damaged package looks installed to pip: only --force-reinstall puts it back.
            if (all.Contains("--force-reinstall")) File.Delete(At("broken"));
            if (all.Contains(" -r ")) { Set("full"); Set("loads"); }
            return 0;
        }
        if (first == "-m" && a[i + 1] == "PyInstaller") {
            Directory.CreateDirectory("dist\\YT Downloader\\_internal");
            return 0;
        }
        if (first.EndsWith("appinfo.py")) {
            bool imports = all.EndsWith(" imports");
            if (!imports && Env("BAD_PINS") == "1") return 1;
            return Has(imports ? "loads" : "full") && !Has("broken") ? 0 : 1;
        }
        if (first.EndsWith("prepare.py")) Console.WriteLine("9.9.9");
        return 0;
    }
}
"""
_standin_exes: list = []


def _standins() -> tuple:
    """(console program, windowless program), compiled once with the C# compiler every Windows has."""
    if not _standin_exes:
        import subprocess
        csc = os.path.join(os.environ["SystemRoot"], "Microsoft.NET", "Framework64", "v4.0.30319", "csc.exe")
        src = os.path.join(TMP, "standin.cs")
        with open(src, "w", encoding="utf-8") as f:
            f.write(_STANDIN_CS)
        for kind, name in (("exe", "standin.exe"), ("winexe", "standinw.exe")):
            out = os.path.join(TMP, name)
            r = subprocess.run([csc, "/nologo", f"/target:{kind}", f"/out:{out}", src], capture_output=True,
                               text=True, creationflags=0x08000000)
            assert r.returncode == 0, r.stdout + r.stderr
            _standin_exes.append(out)
    return tuple(_standin_exes)


class _Bat:
    """A folder (with spaces in its path) holding a copy of a .bat file, stand-ins on the PATH and a log."""

    def __init__(self, *files, path_python=True):
        root = os.path.dirname(os.path.abspath(engine.__file__))
        self.console, self.windowless = _standins()
        self.base = tempfile.mkdtemp(prefix="bat test ", dir=TMP)
        self.app, self.bin, self.state = (os.path.join(self.base, n) for n in ("the app (1)", "bin", "state"))
        for d in (self.app, self.bin, self.state):
            os.makedirs(d)
        for name in files:
            shutil.copy(os.path.join(root, name), os.path.join(self.app, name))
        for name in (["py", "python"] if path_python else []) + ["winget"]:
            shutil.copy(self.console, os.path.join(self.bin, name + ".exe"))
        self.venv = os.path.join(self.app, ".venv")
        self.vpy = os.path.join(self.venv, "Scripts", "python.exe")

    def have_venv(self, *state, stamp=None):
        os.makedirs(os.path.dirname(self.vpy), exist_ok=True)
        shutil.copy(self.console, self.vpy)
        shutil.copy(self.windowless, os.path.join(self.venv, "Scripts", "pythonw.exe"))
        for s in state:
            open(os.path.join(self.state, s), "w").close()
        if stamp:
            with open(os.path.join(self.venv, ".updated"), "w") as f:
                f.write(stamp + "\n")

    def run(self, bat, *args, launches=True, **env) -> tuple:
        """(exit code, what it printed, what the stand-ins were asked)."""
        import subprocess
        log = os.path.join(self.state, "log.txt")
        if os.path.exists(log):
            os.remove(log)
        system = os.environ["SystemRoot"] + r"\System32"
        e = dict(os.environ, PATH=";".join([self.bin, system, system + r"\WindowsPowerShell\v1.0"]),
                 STANDIN_DIR=self.state, STANDIN_W=self.windowless, **env)
        r = subprocess.run(f'"{system}\\cmd.exe" /c ""{os.path.join(self.app, bat)}" {" ".join(args)}"', env=e,
                           capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL,
                           timeout=120, creationflags=0x08000000)
        asked, end = "", time.time() + 10
        while True:
            if os.path.exists(log):
                try:
                    with open(log, encoding="utf-8") as f:
                        asked = f.read()
                except OSError:  # the started app is writing its line this moment
                    pass
            if not launches or "pythonw " in asked or time.time() > end:
                return r.returncode, r.stdout + r.stderr, asked
            time.sleep(0.05)

    def has(self, state) -> bool:
        return os.path.exists(os.path.join(self.state, state))


@check
def run_bat_setup():
    """run.bat: every start looks at what is there; a half-made or damaged .venv is repaired, changed requirements
    are installed, a whole one goes on working offline, a wrong Python is refused, and nothing is changed while
    someone else holds the lock. Nothing real is installed: stand-ins answer for Python, pip and winget."""
    files = ("run.bat", "requirements.txt", "appinfo.py")
    old_day = "Mon 01/01/2001"

    b = _Bat(*files)  # first start
    code, out, asked = b.run("run.bat")
    assert code == 0 and "-m venv" in asked and "-r " in asked and "pythonw " in asked, (out, asked)
    code, out, asked = b.run("run.bat")  # the next one, the same day: looked at, then straight to the app
    assert code == 0 and "setup-check" in asked and "-m pip" not in asked and "-m venv" not in asked, (out, asked)
    assert "pythonw " in asked, (out, asked)
    os.remove(os.path.join(b.venv, "Scripts", "pythonw.exe"))  # a launcher gone: made again
    code, out, asked = b.run("run.bat")
    assert code == 0 and "-m venv --clear" in asked and "pythonw " in asked, (out, asked)
    open(os.path.join(b.state, "broken"), "w").close()  # a damaged package that pip takes for installed
    code, out, asked = b.run("run.bat")
    assert code == 0 and "--force-reinstall" in asked and not b.has("broken") and "pythonw " in asked, (out, asked)

    b = _Bat(*files)  # pip itself is gone
    b.have_venv("nopip", stamp=old_day)
    code, out, asked = b.run("run.bat")
    assert code == 0 and "-m ensurepip" in asked and "-r " in asked and "pythonw " in asked, (out, asked)
    assert "-m venv" not in asked, asked

    b = _Bat(*files)  # someone else is setting up or updating: wait, then go on; held the whole time it works
    import threading

    import appinfo
    b.have_venv("slow", stamp=old_day)
    got: list = []
    held = appinfo.lock_setup(b.venv)
    runner = threading.Thread(target=lambda: got.append(b.run("run.bat")))
    runner.start()
    time.sleep(3)
    assert not os.path.exists(os.path.join(b.state, "log.txt")) and not got, "it went on although .venv is in use"
    appinfo.unlock_setup(held)
    end = time.time() + 20
    while not os.path.exists(os.path.join(b.state, "log.txt")) or "-m pip" not in open(
            os.path.join(b.state, "log.txt")).read():
        assert time.time() < end, "it never went on"
        time.sleep(0.1)
    assert appinfo.lock_setup(b.venv) is None, "run.bat installs without holding the lock"
    runner.join(60)
    code, out, asked = got[0]
    assert code == 0 and "Waiting for another" in out and "pythonw " in asked, (out, asked)
    free = appinfo.lock_setup(b.venv)
    assert free, "the lock stays after run.bat is done"
    appinfo.unlock_setup(free)

    import subprocess  # a folder nothing can be written to: a working environment still starts, at once
    b = _Bat(*files)
    b.have_venv("full", "loads", stamp=old_day)
    everyone = "*S-1-1-0"
    subprocess.run(["icacls", b.app, "/deny", everyone + ":(OI)(CI)(WD,AD)"], capture_output=True, check=True)
    try:
        t0 = time.time()
        code, out, asked = b.run("run.bat")
        assert code == 0 and "pythonw " in asked and "-m pip" not in asked and time.time() - t0 < 30, (out, asked)
        os.remove(os.path.join(b.state, "loads"))  # one that doesn't load: said, not set up
        code, out, asked = b.run("run.bat", launches=False)
        assert code == 1 and "can't be written" in out and "-m pip" not in asked, (code, out, asked)
    finally:
        subprocess.run(["icacls", b.app, "/remove:d", everyone], capture_output=True)

    b = _Bat(*files)  # setup that stopped halfway: python is there, the libraries are not
    b.have_venv()
    code, out, asked = b.run("run.bat")
    assert "-r " in asked and "-m venv" not in asked and b.has("full") and "pythonw " in asked, (out, asked)

    b = _Bat(*files)  # first setup without internet: no start
    code, out, asked = b.run("run.bat", launches=False, PIP_FAILS="1")
    assert code == 1 and "Setup failed" in out and "pythonw " not in asked, (code, out, asked)

    b = _Bat(*files)  # a whole 1.9.0 environment, no internet: goes on, nothing installed again
    b.have_venv("full", "loads", stamp=old_day)
    code, out, asked = b.run("run.bat", PIP_FAILS="1")
    assert code == 0 and "-r " not in asked and "-m venv" not in asked and "pythonw " in asked, (out, asked)
    assert "no internet" in out, out

    b = _Bat(*files)  # requirements.txt names other versions now
    b.have_venv("full", "loads", stamp=old_day)
    b.run("run.bat")
    with open(os.path.join(b.app, "requirements.txt"), "a") as f:
        f.write("pillow==99.0.0\n")
    code, out, asked = b.run("run.bat", BAD_PINS="1", PIP_FAILS="1")  # offline: the app still starts
    assert code == 0 and "-r " in asked and "pythonw " in asked, (out, asked)
    os.remove(os.path.join(b.state, "full"))
    code, out, asked = b.run("run.bat")
    assert "-r " in asked and b.has("full") and "pythonw " in asked, (out, asked)

    b = _Bat(*files)  # a half-made environment on a Python that is too old: made again
    b.have_venv()
    code, out, asked = b.run("run.bat", VENV_OLD="1")
    assert "-m venv --clear" in asked and b.has("full"), (out, asked)

    b = _Bat(*files)  # only an old or 32-bit Python on the PC
    code, out, asked = b.run("run.bat", launches=False, PY_OLD="1")
    assert "3.11 or newer" in out and "-m venv" not in asked and "winget install" in asked and code == 0, (out, asked)
    code, out, asked = b.run("run.bat", launches=False, PY_OLD="1", WINGET_FAILS="1")
    assert code == 1 and "couldn't install" in out and "Done." not in out, (code, out)

    b = _Bat(*files, path_python=False)  # no Python at all
    code, out, asked = b.run("run.bat", launches=False)
    assert "was not found" in out and "winget install" in asked, (out, asked)


@check
def build_writes_versions():
    """build_exe.bat: stops when the window libraries differ, and writes down what went into the build.
    Stand-ins answer for Python, NSIS, deno and ffmpeg: nothing is built."""
    b = _Bat("build_exe.bat", "requirements.txt", "appinfo.py")
    b.have_venv("full", "loads")
    shutil.copy(b.console, os.path.join(b.venv, "Scripts", "deno.exe"))
    os.makedirs(os.path.join(b.app, "tools"))
    shutil.copy(b.console, os.path.join(b.app, "tools", "ffmpeg.exe"))
    pf = os.path.join(b.base, "Program Files")
    os.makedirs(os.path.join(pf, "NSIS"))
    shutil.copy(b.console, os.path.join(pf, "NSIS", "makensis.exe"))
    env = {"ProgramFiles(x86)": pf}
    code, out, asked = b.run("build_exe.bat", "nopause", launches=False, BAD_PINS="1", **env)
    assert code == 1 and "differ from requirements.txt" in out and "PyInstaller" not in asked, (code, out, asked)
    code, out, asked = b.run("build_exe.bat", "nopause", launches=False, **env)
    assert code == 0, (code, out, asked)
    assert "pyinstaller==" in asked.replace('"', ""), "PyInstaller must be asked for at one version"
    with open(os.path.join(b.app, "dist", "release", "versions.txt"), encoding="utf-8", errors="replace") as f:
        text = f.read()
    for part in ("YT Downloader 9.9.9", "Python 3.99.0 64bit", "deno 9.9.9", "ffmpeg version 9.9.9", "NSIS v9.99",
                 "pyinstaller==6.22.3"):
        assert part in text, (part, text)
    assert "ffmpeg-check" in asked and os.path.isfile(os.path.join(b.app, "dist", "YT Downloader", "_internal", "ffmpeg.exe")), asked


@check
def own_ffmpeg():
    """The built app uses the ffmpeg in its _internal folder, and only the tested one goes into a build."""
    import appinfo
    d = tempfile.mkdtemp(dir=TMP)
    os.mkdir(os.path.join(d, "_internal"))
    exe = os.path.join(d, "_internal", "ffmpeg.exe")
    assert "missing" in appinfo.ffmpeg_problem(exe)
    touch(exe)
    assert "tested" in appinfo.ffmpeg_problem(exe)
    was = sys.executable
    sys.frozen, sys.executable = True, os.path.join(d, "YT Downloader.exe")
    try:
        assert engine.find_ffmpeg() == exe, engine.find_ffmpeg()
    finally:
        sys.executable = was
        del sys.frozen
    tools = os.path.join(engine.app_dir(), "tools", "ffmpeg.exe")
    if os.path.isfile(tools):
        assert engine.find_ffmpeg() == tools and appinfo.ffmpeg_problem(tools) == "", tools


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


LIVE = {"live": live, "live_tiktok": live_tiktok}
LIMIT, LIVE_LIMIT = 240, 900  # seconds for one check


# --------------------------------------------------------------------------- #
# Inside: the checks, one after the other. Outside: watches them
# --------------------------------------------------------------------------- #
def inside(names_, report) -> int:
    broken: list = []  # errors in threads: nobody would hear of them
    threading.excepthook = lambda a: broken.append("".join(
        traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)))

    def tell(what, name=""):
        with open(report, "a", encoding="utf-8") as f:
            f.write(json.dumps([what, name]) + "\n")

    def in_a_thread():
        text = broken[0]
        broken.clear()
        return f"an error in a thread: {text.strip().splitlines()[-1]}\n{text}"
    for n in names_:
        tell("start", n)
        before = threading.enumerate()
        try:
            left = {**CHECKS, **LIVE}[n]()
            assert left is None, f"a check must do its work and return nothing, not {left!r}"
            runner.threads_done(before)
            why = ""
        except Exception as e:  # noqa: BLE001
            why = f"{type(e).__name__}: {e}"
        if broken:  # (one that was late belongs to a check before this one)
            why = (why + "\n" + in_a_thread()).strip()
        print(f"FAIL  {n}: {why}" if why else f"PASS  {n}", flush=True)
        tell("fail" if why else "pass", n)
    if broken:
        print(f"FAIL  {names_[-1]}: {in_a_thread()}", flush=True)
        tell("fail", names_[-1])

    def while_ending(a):  # Python only prints these, and would still end with code 0
        print("".join(traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)), flush=True)
        os._exit(6)
    sys.unraisablehook = while_ending
    tell("end")
    return 0


def watch(names_, limits) -> dict:
    """Run these checks in a process of their own, and again with the rest when one ends it. {name: passed}"""
    results: dict = {}
    while todo := [n for n in names_ if n not in results]:
        fd, report = tempfile.mkstemp(dir=TMP, suffix=".report")
        os.close(fd)
        temp = os.path.join(TMP, "temp")  # a check that is ended can't tidy up its job files itself
        os.makedirs(temp, exist_ok=True)
        proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--inside", ",".join(todo), report, TMP],
                                env={**os.environ, "TEMP": temp, "TMP": temp, **({} if set(LIVE) & set(todo) else runner.offline())})
        group = runner.Together(proc._handle)
        now, since, over, seen = None, time.monotonic(), False, 0
        try:
            while True:
                ended = proc.poll() is not None  # looked at first: what it told before that is read below
                with open(report, encoding="utf-8") as f:
                    told = [json.loads(x) for x in f if x.endswith("\n")]
                for what, name in told[seen:]:
                    now, since, over = (name if what == "start" else None), time.monotonic(), what == "end"
                    if what in ("pass", "fail"):
                        results[name] = what == "pass"
                seen = len(told)
                if ended:
                    break
                if time.monotonic() - since > limits.get(now, 120):  # 120: starting up, or ending
                    group.close()
                    proc.wait(30)
                    if now:
                        print(f"FAIL  {now}: still running after {limits[now]:g} s", flush=True)
                        results[now] = False
                        now = None
                        break
                time.sleep(0.05)
        finally:
            group.close()
        if now:
            print(f"FAIL  {now}: ended the test program before the check was over (code {proc.returncode})", flush=True)
            results[now] = False
        elif not seen:
            print(f"FAIL  {todo[0]}: the test program didn't get as far as its first check (code {proc.returncode})", flush=True)
            results[todo[0]] = False
            break  # nor would it the next time
        elif (not over or proc.returncode) and results[told[-1 - over][1]]:  # in between two checks, or at the very end
            print(f"FAIL  {told[-1 - over][1]}: ended the test program right after it (code {proc.returncode})", flush=True)
            results[told[-1 - over][1]] = False
    return results


def main(argv):
    o = runner.options(argv, flags=("--live",), values=("--only", "--limit"))
    limit = runner.seconds(o.get("--limit"), LIMIT)
    names_ = runner.pick(o.get("--only"), CHECKS)
    limits = dict.fromkeys(names_, limit)
    if "--live" in o:
        names_ += LIVE
        limits.update(dict.fromkeys(LIVE, max(limit, LIVE_LIMIT)))
    runner.end_together()
    results = watch(names_, limits)
    never = [n for n in names_ if n not in results]
    if never:
        print(f"Never ran: {', '.join(never)}")
    passed = sum(results.values())
    print(f"\n{passed} passed, {len(names_) - passed} failed")
    return 0 if names_ and passed == len(names_) else 1


runner.extra(globals())
if __name__ == "__main__":
    if sys.argv[1:2] == ["--inside"]:
        sys.exit(inside(sys.argv[2].split(","), sys.argv[3]))
    sys.exit(main(sys.argv[1:]))
