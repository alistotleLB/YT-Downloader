"""Checks for engine.py. No window opens.

    .venv\\Scripts\\python.exe tests\\check_engine.py              all offline checks (no internet)
    .venv\\Scripts\\python.exe tests\\check_engine.py --only names one check
    .venv\\Scripts\\python.exe tests\\check_engine.py --live       also real downloads from YouTube (needs internet)
"""
from __future__ import annotations

import atexit
import os
import shutil
import sys
import tempfile
import threading

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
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


@check
def options():
    o = engine.build_ydl_opts(Options(out_dir="X:/out"))
    assert o["ignoreerrors"] is True
    pick = Options(out_dir="X:/out", format_id="137+140", merge="mp4", height=1080, family="H.264")
    o = engine.build_ydl_opts(pick)
    assert o["format"] == "137+140/bv*+ba/b"
    assert o["format_sort"] == ["vcodec:h264", "res:1080", "acodec:aac"], o["format_sort"]
    o = engine.build_ydl_opts(Options(out_dir="X:/out", format_id="313+251", height=2160, family="VP9"))
    assert o["format_sort"] == ["res:2160"]


@check
def table():
    t = engine.format_table_text({"formats": [{"format_id": "1", "ext": None, "vcodec": "avc1", "height": 720}]})
    assert "720p" in t


@check
def errors():
    region = engine.friendly_error(Exception("ERROR: This content is restricted in your country (message)"))
    assert "Sign-in" not in region, region
    age = engine.friendly_error(Exception("ERROR: [youtube] x: Sign in to confirm your age. This video may be..."))
    assert "Sign-in" in age
    age2 = engine.friendly_error(Exception("ERROR: This video is age-restricted"))
    assert "Sign-in" in age2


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
def result_already_there():
    def s(p):
        p["logger"].debug("[download] X:/out/T - 1080p [x].mp4 has already been downloaded")
        return video()
    last = run_fake(s)[-1]
    assert last["status"] == "done" and last["detail"].startswith("Already in folder"), last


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
    assert again["detail"].startswith("Already in folder"), again
    subs = run(picks[0], subtitles=True)
    assert subs["status"] == "done", subs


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
    if "--live" in argv:
        try:
            live()
            print("PASS  live")
        except Exception as e:  # noqa: BLE001
            failed += 1
            print(f"FAIL  live: {type(e).__name__}: {e}")
    print(f"\n{len(names_) + ('--live' in argv) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
