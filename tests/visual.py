"""Screenshots of the real app, taken without ever interrupting whoever is using the PC.

    .venv\\Scripts\\python.exe tests\\visual.py              all screens -> dist\\visual\\NN-name.png
    .venv\\Scripts\\python.exe tests\\visual.py --only 03    one screen
    .venv\\Scripts\\python.exe tests\\visual.py --screens    small and scaled screens -> screen-*.png
    .venv\\Scripts\\python.exe tests\\visual.py --exe        the built exe (build_exe.bat first): fresh
                                                      install, second start, first start after an update
    add --quiet to run on a separate, invisible Windows desktop instead (nothing appears at all)

How it stays out of the way: the app's windows are real, visible and full size, but each one opens behind
all other windows without taking the keyboard (YTDL_TEST_BEHIND: see open_behind() in app.py) and never
raises itself. Pictures are taken with PrintWindow, which works on covered windows. The run fails if any
window of ours ever becomes the foreground window, if a screen raises an error (also one the app only wrote into its
log), if a picture that was asked for is missing, or if one shows nothing but a single colour. Nobody compares what is
on the pictures: a person has to look. Settings and log go to a
temporary folder (YTDL_TEST_DATA_DIR), never the real ones. No internet is used.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as W
import glob
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import runner  # noqa: E402

OUT = os.path.join(ROOT, "dist", "visual")
SHOTS_DIR = os.environ.get("YTDL_TEST_SHOTS", OUT)  # inside: a folder of this run, so two runs never mix their pictures
DESKTOP = "ytdl_quiet_test"
# Every picture a whole run has to bring back. A new one goes in here too, or the run fails.
SHOTS = tuple("""
    01-empty 02-preview 03-queue 03b-queue-middle 03c-queue-end 04-quit-dialog 05-quit-over-app 05b-quit-dialog-finishing
    06-engine-checking 07-engine-check 08-folder-error 09-small-window 10-tour-1 11-tour-2 12-tour-3 13-tour-4
    14-about-update-available 15-about-updating 16-about-updated 16b-about-update-failed 17-about-offline
    18-whats-new 19-footer-update-available 20-readme-main 21-readme-about 22-about-app-downloading
    23-about-app-download-failed 24-about-app-ready 25-footer-app-ready 26-update-whats-new 27-tab-active
    27b-tab-finished 28-paused 29-audio-mode 30-title-and-subtitles 31-menu-settings 32-menu-row
    33-menu-subtitles 33b-menu-subtitles-off 34-menu-resolution 35-playlist-not-supported 36-tiktok-profile
    37-tiktok-preview 38-menu-settings-ticked 39-update-while-downloading 40-part-start 41-part-chosen
    42-part-three 42b-part-added 43-part-audio 44-part-small-window 44b-part-small-window-one
    44c-whole-small-window 44d-part-small-window-dragging 45-part-typed-wrong 46-part-no-pictures 47-part-tiktok
    48-part-rows 49-part-gone-past-end 49b-part-gone-no-cut 50-long-list-end 50b-long-list-second-page
""".split())
EXE_SHOTS = ("exe-01-fresh-install", "exe-02-second-start", "exe-03-after-update")
SCREEN_SHOTS = ("1-tour", "2-whole", "3-part")  # for each of SCREENS, and "4-part-scrolled" where it doesn't fit
SCREENS = ("1920x1080@125", "1920x1080@150", "1366x768@100", "1366x768@125", "2560x1440@150", "1280x720@100")

u = ctypes.windll.user32
k = ctypes.windll.kernel32


# --------------------------------------------------------------------------- #
# Outside: start the inside part (behind the user's windows, or with --quiet on an invisible desktop) and
# watch the foreground
# --------------------------------------------------------------------------- #
class _SI(ctypes.Structure):
    _fields_ = [("cb", W.DWORD), ("lpReserved", W.LPWSTR), ("lpDesktop", W.LPWSTR), ("lpTitle", W.LPWSTR),
                ("x", W.DWORD), ("y", W.DWORD), ("xs", W.DWORD), ("ys", W.DWORD), ("xc", W.DWORD),
                ("yc", W.DWORD), ("fill", W.DWORD), ("flags", W.DWORD), ("show", W.WORD), ("r2", W.WORD),
                ("r3", ctypes.c_void_p), ("hin", W.HANDLE), ("hout", W.HANDLE), ("herr", W.HANDLE)]


class _PI(ctypes.Structure):
    _fields_ = [("hp", W.HANDLE), ("ht", W.HANDLE), ("pid", W.DWORD), ("tid", W.DWORD)]


def number(shot: str) -> str:
    return shot.split("-")[0]


def read_options(argv) -> list:
    """Checked once, before anything starts: [(arguments for the inside part, the pictures it has to bring back)]."""
    o = runner.options(argv, flags=("--quiet", "--exe", "--screens"), values=("--only", "--screen"))
    if sum(x in o for x in ("--only", "--exe", "--screens", "--screen")) > 1:
        runner.refuse("--only, --exe, --screens and --screen can't be used together.")
    quiet = ["--quiet"] if "--quiet" in o else []
    if "--exe" in o:
        return [(quiet + ["--exe"], list(EXE_SHOTS))]
    if "--screens" in o or "--screen" in o:  # each screen is a start of its own, as on the real one
        screens = SCREENS if "--screens" in o else runner.pick(o["--screen"], SCREENS)
        return [(quiet + ["--screen", s], [f"screen-{s.replace('@', '-')}-{x}" for x in SCREEN_SHOTS]) for s in screens]
    numbers = runner.pick(o.get("--only"), [number(x) for x in SHOTS])
    return [(quiet + (["--only", ",".join(numbers)] if "--only" in o else []),
             [x for x in SHOTS if number(x) in numbers])]


def wrong_picture(path: str) -> str:
    """Why this can't be a picture of the app, or "". Its edge is left out: a window that stayed empty still has a frame."""
    from PIL import Image
    try:
        with Image.open(path) as im:
            im = im.convert("RGB")
            w, h = im.size
            inner = im.crop((w // 20, h // 8, w - w // 20, h - h // 20))
            return "" if any(lo != hi for lo, hi in inner.getextrema()) else "shows one single colour"
    except FileNotFoundError:
        return "no picture was saved"
    except Exception as e:  # noqa: BLE001
        return f"can't be read ({e})"


def outside(argv) -> int:
    return max([watch(*run) for run in read_options(argv)])


def watch(argv, wanted) -> int:
    os.makedirs(OUT, exist_ok=True)
    runner.end_together()
    quiet = "--quiet" in argv
    hdesk = None
    if quiet:
        u.CreateDesktopW.restype = W.HANDLE
        hdesk = u.CreateDesktopW(DESKTOP, None, None, 0, 0x10000000, None)
        if not hdesk:
            print("Could not create the hidden desktop:", ctypes.GetLastError())
            return 1
    data = tempfile.mkdtemp(prefix="ytdl_visual_")
    temp = os.path.join(data, "temp")  # never the real one: the app removes its old installers there
    os.mkdir(temp)
    shots = os.path.join(data, "shots")
    os.mkdir(shots)
    env = dict(os.environ, YTDL_TEST_DATA_DIR=data, TEMP=temp, TMP=temp, YTDL_TEST_SHOTS=shots)
    if not quiet:
        env["YTDL_TEST_BEHIND"] = "1"  # every window opens behind the user's, without the keyboard
    block = "".join(f"{a}={b}\0" for a, b in env.items()) + "\0"
    si = _SI()
    si.cb = ctypes.sizeof(_SI)
    si.lpDesktop = DESKTOP if quiet else None
    pi = _PI()
    report = os.path.join(data, "report.txt")
    mode = "--inside-exe" if "--exe" in argv else "--inside"
    cmd = subprocess.list2cmdline([sys.executable, "-I", os.path.abspath(__file__), mode, report] + argv)
    pids_file = report + ".pids"  # the exe's process ids, written by the inside part
    ours, last_read = set(), 0.0
    t0 = time.monotonic()
    ok = k.CreateProcessW(None, ctypes.create_unicode_buffer(cmd), None, None, False,
                          0x08000000 | 0x00000400, ctypes.create_unicode_buffer(block), ROOT,
                          ctypes.byref(si), ctypes.byref(pi))  # CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT
    if not ok:
        print("Could not start the test app:", ctypes.GetLastError())
        return 1
    group, stolen, late = runner.Together(pi.hp), [], False
    while k.WaitForSingleObject(pi.hp, 5) == 0x102:  # still running
        h = u.GetForegroundWindow()
        pid = W.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if time.monotonic() - last_read > 0.2:
            last_read = time.monotonic()
            try:
                with open(pids_file) as f:
                    ours = {int(x) for x in f.read().split()}
            except (OSError, ValueError):
                pass
        if (pid.value == pi.pid or pid.value in ours) and not stolen:
            stolen.append(time.monotonic() - t0)
        if time.monotonic() - t0 > 420:
            late = True
            break
    group.close()
    k.WaitForSingleObject(pi.hp, 30000)
    code = W.DWORD()
    k.GetExitCodeProcess(pi.hp, ctypes.byref(code))
    k.CloseHandle(pi.hp)
    k.CloseHandle(pi.ht)
    if hdesk:
        u.CloseDesktop(hdesk)
    wrong = ["it was still running after 420 s"] if late else []
    text = "(no report)"
    if os.path.exists(report):
        with open(report, encoding="utf-8") as f:
            text = f.read().strip()
    else:
        wrong.append("there is no report: the app ended before the last screen")
    if code.value:
        wrong.append(f"the app ended with code {code.value}")
    if "ERRORS" in text:
        wrong.append("a screen raised an error")
    if "--exe" not in argv and not any(os.path.exists(os.path.join(x, "YT Downloader.log")) for x in (data, temp)):
        wrong.append("the app wrote no log, so nobody knows what went wrong")
    logged = runner.app_errors(data)
    if logged:
        wrong.append("the app wrote errors into its log:\n" + "\n".join(logged))
    if "--screen" in argv and "The settings fit: yes" not in text:
        wanted = [*wanted, wanted[-1].replace(SCREEN_SHOTS[-1], "4-part-scrolled")]
    made = [x for x in text.splitlines() if re.fullmatch(r"[\w@-]+", x)]
    known = (*SHOTS, *EXE_SHOTS)
    for name in dict.fromkeys(wanted + made):
        why = "" if name in made else "the app never came to it"
        why = why or ("" if name in known or name.startswith("screen-") else "it isn't in the list SHOTS")
        why = why or wrong_picture(os.path.join(shots, name + ".png"))
        if why:
            wrong.append(f"{name}: {why}")
    if stolen:
        wrong.append("the app took the foreground")
    if not os.environ.get("YTDL_TEST_EXTRA"):  # (a trial's pictures are nobody's)
        to = os.path.join(OUT, "failed") if wrong else OUT  # the good ones from before stay until there are new good ones
        os.makedirs(to, exist_ok=True)
        for name in made:
            if os.path.exists(os.path.join(shots, name + ".png")):
                shutil.copyfile(os.path.join(shots, name + ".png"), os.path.join(to, name + ".png"))
        print(f"Screens saved to {to}  ({time.monotonic() - t0:.1f} s)")
    shutil.rmtree(data, ignore_errors=True)  # test settings, log, report and pictures
    print(text.rstrip())
    print("Foreground: " + ("TAKEN by the test app after %.1f s" % stolen[0] if stolen else "never taken (quiet)"))
    print("FAIL  " + "\nFAIL  ".join(wrong) if wrong else f"PASS  {len(wanted)} of {len(wanted)} pictures", flush=True)
    return 1 if wrong else 0


# --------------------------------------------------------------------------- #
# Inside: drive the real app into each screen and capture it
# --------------------------------------------------------------------------- #
WRITTEN = ("settings.json", "queue.json", "crash.log", "YT Downloader.log")  # what the app writes next to itself


def copy_built(src: str) -> str:
    """The built app in a folder of its own: --exe starts that one, so the settings and list beside the real
    one are never touched. Hard links, so nothing is written twice; what the app writes itself is left out."""
    for old in glob.glob(os.path.join(tempfile.gettempdir(), "ytdl_exe_*")):  # left by a stopped run
        pid = os.path.basename(old).split("_")[2]
        h = k.OpenProcess(0x1000, False, int(pid)) if pid.isdigit() else 1
        if h:
            k.CloseHandle(h)
        else:
            remove_copy(old)
    dst = tempfile.mkdtemp(prefix=f"ytdl_exe_{os.getpid()}_")
    for folder, dirs, files in os.walk(src):
        rel = os.path.relpath(folder, src)
        if rel == ".":
            dirs[:] = [d for d in dirs if d != "thumbs"]
            files = [f for f in files if not f.startswith((*WRITTEN, "Uninstall"))]  # with an uninstaller beside it the app
            # takes itself for the installed one, and would use the real settings
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
        for name in files:
            a, b = os.path.join(folder, name), os.path.join(dst, rel, name)
            try:
                os.link(a, b)
            except OSError:  # another disk
                shutil.copy2(a, b)
    return dst


def remove_copy(folder: str) -> None:
    for _ in range(20):  # a program that was just ended can hold its files a moment longer
        shutil.rmtree(folder, ignore_errors=True)
        if not os.path.exists(folder):
            return
        time.sleep(0.25)


def grab(win, path):
    from PIL import Image

    g = ctypes.windll.gdi32
    hwnd = win if isinstance(win, int) else int(win.wm_frame(), 16)
    r = W.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    class BIH(ctypes.Structure):
        _fields_ = [("s", W.DWORD), ("w", W.LONG), ("h", W.LONG), ("p", W.WORD), ("b", W.WORD),
                    ("c", W.DWORD), ("x1", W.DWORD), ("x2", W.LONG), ("x3", W.LONG), ("x4", W.DWORD),
                    ("x5", W.DWORD)]
    bi = BIH(ctypes.sizeof(BIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    hdc = u.GetWindowDC(hwnd)
    mdc = bmp = old = None
    try:
        mdc = g.CreateCompatibleDC(hdc)
        bmp = g.CreateCompatibleBitmap(hdc, w, h)
        old = g.SelectObject(mdc, bmp)
        drawn = u.PrintWindow(hwnd, mdc, 2)  # PW_RENDERFULLCONTENT
        g.SelectObject(mdc, old)  # Windows: a bitmap must not be selected while it is read or deleted
        old = None
        if not drawn or g.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0) != h:
            raise OSError(f"Windows gave no picture of the window for {os.path.basename(path)}")
    finally:
        if old:
            g.SelectObject(mdc, old)
        if bmp:
            g.DeleteObject(bmp)
        if mdc:
            g.DeleteDC(mdc)
        u.ReleaseDC(hwnd, hdc)
    Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB").save(path)


class _Done(Exception):
    pass


def inside(argv) -> int:
    report_path = argv[argv.index("--inside") + 1]
    only = argv[argv.index("--only") + 1] if "--only" in argv else None
    sys.path.insert(0, ROOT)
    lines, errors = [], []
    screen = argv[argv.index("--screen") + 1] if "--screen" in argv else None  # e.g. 1920x1080@150
    import app
    from engine import Job, Options
    from PIL import Image, ImageDraw

    if screen:  # customtkinter's scaling and a work area without the taskbar stand in for that screen
        import customtkinter as ctk
        sw, sh, percent = (int(x) for x in screen.replace("@", "x").split("x"))
        ctk.ScalingTracker.activate_high_dpi_awareness()
        dpi = u.GetDpiForSystem() / 96
        ctk.set_window_scaling(percent / 100 / dpi)
        ctk.set_widget_scaling(percent / 100 / dpi)
        app.App._work_area = lambda self: (0, 0, sw, sh - round(48 * percent / 100))
    out_dir = os.path.join(os.environ.get("YTDL_TEST_DATA_DIR") or tempfile.gettempdir(), "downloads")

    def no_clipboard(self, **k):  # the real one may hold a link
        raise app.tk.TclError("the tests have no clipboard")
    app.App.clipboard_get = no_clipboard
    def no_download(job):
        raise AssertionError(f"a screen started a real download: {job.url}")
    app.engine.JobProcess = no_download
    shown_folder, app.default_download_dir = app.default_download_dir(), lambda: out_dir
    app.reveal = lambda path: errors.append(f"Explorer was opened for {path}")
    a = app.App()
    a.unbind("<FocusIn>")  # don't pick up whatever link is on the real clipboard
    def no_lookup(*_):  # the links in these screens are made up: never ask the sites about them
        raise app._Superseded()
    a._probe = no_lookup
    a.report_callback_exception = lambda *e: errors.append("".join(traceback.format_exception(*e)))
    threading.excepthook = lambda e: errors.append("".join(traceback.format_exception(
        e.exc_type, e.exc_value, e.exc_traceback)))
    if not screen:
        a.geometry("1320x840+20+20")

    def settle(sec=0.4):
        end = time.time() + sec
        while time.time() < end:
            a.update()
            time.sleep(0.02)

    def picture(sky, ground, sun):
        im = Image.new("RGB", (640, 360), sky)
        d = ImageDraw.Draw(im)
        d.rectangle((0, 230, 640, 360), fill=ground)
        d.ellipse((sun, 50, sun + 100, 150), fill="#e8c35a")
        return im

    def row(title, pic=None, duration=None, size="", opts=None, **state):
        opts = opts or Options(out_dir=out_dir, format_id="137+140", merge="mp4", height=1080, family="H.264")
        job = Job(a.next_id, "https://www.youtube.com/watch?v=dQw4w9WgXcQ", opts, title=title,
                  cancel=threading.Event())
        a.next_id += 1
        a.empty.grid_remove()
        r = app.Row(a.list, job, a._cancel_row, a._retry_row, on_pause=a._pause_row, on_remove=a._remove_row,
                    thumb=pic, duration=duration, size=size)
        a.rows[job.id] = r
        r.fit(a.list._parent_canvas.winfo_width())
        r.update_state(**state)
        a._refresh_tabs()
        return r

    def preview():
        a._reset_preview()  # another video: the same link again would keep what was chosen
        im = picture("#1d3b2a", "#2f5d3a", 440)
        info = {"title": "Night exterior lighting: three setups compared", "uploader": "Grip & Gaffer Notes",
                "duration": 1124, "is_playlist": False, "count": 1, "problem": None, "warnings": [],
                "table": "", "analysis": {
                    "versions": [
                        {"label": "2160p · VP9 · ~1.4 GB", "vid": "313", "aid": "251", "height": 2160, "fps": 30,
                         "family": "VP9", "hdr": "", "size": 1.4e9, "merge": None},
                        {"label": "1080p · H.264 · ~210.6 MB", "vid": "137", "aid": "140", "height": 1080,
                         "fps": 30, "family": "H.264", "hdr": "", "size": 2.1e8, "merge": "mp4"}],
                    "max_height": 2160, "audio_kbps": 129, "families": [("VP9", 2160), ("H.264", 1080)]}}
        url = "https://youtu.be/k3Lr9Q2vX0M"
        a._set_url_text(url)
        a._last_text = url  # no lookup, and none that is still waiting from a link before
        if a._debounce:
            a.after_cancel(a._debounce)
            a._debounce = None
        a._show_info(url, info, im)

    def frame(sec, w, h):
        """The sample video at `sec`: another setup every two minutes, the lamp moving slowly across."""
        looks = [("#1d3b2a", "#2f5d3a"), ("#20364d", "#455a64"), ("#4d2020", "#a65d3a"), ("#3a2f4d", "#6b4f3a"),
                 ("#101830", "#303850")]
        sky, ground = looks[int(sec // 130) % len(looks)]
        im = Image.new("RGB", (w, h), sky)
        d = ImageDraw.Draw(im)
        horizon = h * (0.55 + 0.1 * (int(sec // 130) % 3))
        d.rectangle((0, horizon, w, h), fill=ground)
        r, x = min(w, h) * 0.14, w * (0.15 + 0.7 * (sec % 130) / 130)
        d.ellipse((x - r, h * 0.3 - r, x + r, h * 0.3 + r), fill="#e8c35a")
        px = w * (0.75 - 0.5 * (sec % 97) / 97)
        d.rectangle((px, horizon - h * 0.22, px + w * 0.05, horizon + h * 0.12), fill="#0d0f12")
        return im

    def sheets(w, h, fps, dur):
        """A stand-in for YouTube's preview pictures: 3x3 frames on a sheet, drawn when asked for."""
        n = int(dur * fps / 9) + 1
        return {"urls": [f"https://i.example/{w}x{h}/{fps}/{i}" for i in range(n)], "w": w, "h": h, "cols": 3,
                "rows": 3, "fps": fps}

    def fetch(url):
        import io
        size, fps, i = url.split("/")[-3:]
        w, h = (int(x) for x in size.split("x"))
        im = Image.new("RGB", (3 * w, 3 * h))
        for c in range(9):
            im.paste(frame((int(i) * 9 + c) / float(fps), w, h), (c % 3 * w, c // 3 * h))
        b = io.BytesIO()
        im.save(b, "PNG")
        return b.getvalue()
    app.engine.fetch_thumbnail = fetch

    def with_pictures(dur=1124, w=160, h=90):
        a.info["storyboard"] = {"strip": sheets(w, h, 0.1, dur), "large": sheets(2 * w, 2 * h, 0.2, dur)}

    def drag(x0, x1, up=True):
        """A real press, drag and release on the timeline, by position in seconds."""
        t, y = a.timeline, a.timeline.winfo_height() // 2
        t.event_generate("<Button-1>", x=x0, y=y)
        for k in range(1, 6):
            t.event_generate("<B1-Motion>", x=x0 + (x1 - x0) * k // 5, y=y)
        if up:
            t.event_generate("<ButtonRelease-1>", x=x1, y=y)
        settle(0.2)

    def fill_queue():
        row("Night exterior lighting: three setups compared", picture("#1d3b2a", "#2f5d3a", 440), 1124,
            "~201.3 MB", status="downloading", progress=0.42, speed="6.8 MB/s", eta=21)
        row("Interview tips for documentary producers", picture("#3a2f4d", "#6b4f3a", 120), 845, status="done",
            progress=1.0, detail="Done · 1080p H.264 · 153.1 MB", size="153.1 MB",
            filepath=os.path.join(out_dir, "x.mp4"))
        row("Location sound basics (full course)", picture("#20364d", "#455a64", 300), None,
            opts=Options(out_dir=out_dir, playlist=True), status="done", progress=1.0,
            detail="Done · 48 of 50 videos · 2 unavailable", filepath=out_dir)
        row("Colour grading a music video from start to finish", picture("#4d2020", "#a65d3a", 500), 2710,
            opts=Options(out_dir=out_dir, format_id="313+251", height=2160, family="VP9"), status="done",
            progress=1.0, detail="Already in folder · 2160p VP9 · 1.4 GB", size="1.4 GB", filepath=out_dir)
        row("Members-only behind the scenes", status="error",
            detail="Join this channel to get access to members-only content  → Open Settings (the gear), pick your "
                   "browser under “Sign in through your browser” and try again.")
        row("A very long title that keeps going to check how the queue row copes when a channel writes "
            "an entire sentence as the name of its video", status="cancelled", detail="Cancelled")
        row("Drone shots: settings for golden hour", picture("#d98a4a", "#5a3a44", 260), 412, "~96.0 MB",
            status="queued", detail="Waiting in queue…")
        row("Rain sounds for editing (field recording)", picture("#2a3d4d", "#1d2a33", 80), 3600,
            opts=Options(out_dir=out_dir, mode="audio", audio_format="mp3"), status="downloading", progress=0.81,
            speed="2.4 MB/s", eta=7)

    def shot(num, name, win=None):
        if only and num not in only.split(","):  # --only 41 or --only 41,42
            return
        settle()
        path = os.path.join(SHOTS_DIR, f"{num}-{name}.png")
        grab(win or a, path)
        lines.append(f"{num}-{name}")

    def about_shot(num, name):
        settle(0.6)  # past customtkinter's icon swap
        shot(num, name, a.about)

    def small_screen():
        """--screens: a fresh start on a made-up small or scaled screen; what doesn't fit must scroll."""
        shot_as = lambda what: shot("screen", f"{screen.replace(chr(64), chr(45))}-{what}")
        settle(1.5)
        shot_as("1-tour")
        a.end_tour()
        fill_queue()
        preview()
        settle(0.8)
        shot_as("2-whole")
        with_pictures()
        a._set_part_mode(True)
        a._scroll_left(0)
        settle(0.8)
        shot_as("3-part")
        lines.append("The settings fit: " + ("no" if a._left_overflow() else "yes"))
        if a._left_overflow():
            a._scroll_left(10 ** 6)
            settle(0.4)
            shot_as("4-part-scrolled")

    try:
        if screen:
            small_screen()
            raise _Done()
        settle(1.0)
        # A fresh install (no settings file): the tour starts by itself, inside the Downloads card.
        assert a._tour_step == 0, "the first-run tour did not start on a fresh install"
        import json
        with open(app.SETTINGS_PATH, encoding="utf-8") as f:
            saved = json.load(f)
        assert saved.get("tour_seen") is True and saved.get("last_version_seen") == app.APP_VERSION, saved
        assert a.about is None, "What's new must not open on a fresh install"
        # The tour (tour-2 is a README picture): the engine shows as up to date, not "couldn't check".
        was = (a.engine_state, a.engine_msg, a.engine_installed, a.engine_latest)
        a.engine_installed = a.engine_latest = "2026.11.23"
        a._set_engine("current")
        a.dir_var.set(shown_folder)  # shown only, in the picture
        for i in range(len(app.TOUR)):
            settle(0.2)
            shot(f"1{i}", f"tour-{i + 1}")
            a._tour_go(1)
        a.dir_var.set(out_dir)
        a.engine_installed, a.engine_latest = was[2], was[3]
        a._set_engine(was[0], was[1])
        assert a._tour_step is None, "Done on the last step should end the tour"
        shot("01", "empty")
        preview()
        shot("02", "preview")
        fill_queue()
        shot("03", "queue")
        a.list._parent_canvas.yview_moveto(0.35)
        shot("03b", "queue-middle")
        a.list._parent_canvas.yview_moveto(1.0)
        shot("03c", "queue-end")
        a.list._parent_canvas.yview_moveto(0.0)
        # Tabs: only the rows the tab is about, with counts
        a._set_tab("Active")
        assert a.tab_btns["Active"].cget("text") == "Active 2", a.tab_btns["Active"].cget("text")
        shot("27", "tab-active")
        a._set_tab("Finished")
        shot("27b", "tab-finished")
        a._set_tab("Queued")
        a._set_tab("All")
        # A paused download, and audio mode with its own choices
        paused = row("Paused: city timelapse at night", picture("#101830", "#303850", 380), 305, "~88.4 MB",
                     status="downloading", progress=0.37, speed="5.1 MB/s", eta=40)
        paused.update_state(status="paused", detail="Paused")
        assert paused.status == "paused" and a.tab_btns["Active"].cget("text") == "Active 3"
        shot("28", "paused")
        a._set_mode("Audio")
        assert a.q_lbl.cget("text") == "Format" and a.res_field.get() == "MP3"
        shot("29", "audio-mode")
        a._set_mode("Video")
        a.title_var.set("My own name for this file")
        a.sub_var.set(True)
        for code in ("en", "ar", "fr"):
            a.sub_lang_vars[code].set(True)
        a._paint_options()
        assert a.sub_field.get() == "English + 2 more", a.sub_field.get()
        shot("30", "title-and-subtitles")
        # Menus are drawn in the app's own look (not Windows' menus)
        for num, name, opener in (("31", "menu-settings", a._gear_menu), ("32", "menu-row", paused._menu),
                                  ("33", "menu-subtitles", a._sub_menu), ("34", "menu-resolution", a._res_menu)):
            opener()
            settle(0.3)
            m = app.PopupMenu.current
            assert m is not None and m.winfo_exists(), f"{name}: no menu opened"
            # It opens at the control that opened it (not in a corner of the screen).
            u_ = m.under
            near_y = min(abs(m.winfo_rooty() - (u_.winfo_rooty() + u_.winfo_height())),
                         abs(m.winfo_rooty() + m.winfo_height() - u_.winfo_rooty()))
            near_x = min(abs(m.winfo_rootx() - u_.winfo_rootx()),
                         abs(m.winfo_rootx() + m.winfo_width() - (u_.winfo_rootx() + u_.winfo_width())))
            assert near_y < 20 and near_x < 20, (name, m.winfo_rootx(), m.winfo_rooty(), u_.winfo_rootx(),
                                                 u_.winfo_rooty())
            if num == "32":
                labels = [b.cget("text") for b, _ in m.rows]
                assert "Open in YouTube" in labels and "Resume" in labels, labels
            shot(num, name, m)
            m.close()
        a._set_subs(False)  # off: nothing is ticked
        a._sub_menu()
        settle(0.3)
        shot("33b", "menu-subtitles-off", app.PopupMenu.current)
        app.PopupMenu.current.close()
        # Playlists are off for now: a playlist link gets a short note and is not added
        a.title_var.set("")
        a._set_url_text("https://www.youtube.com/playlist?list=PLvisualtest")
        a._start_fetch()
        settle(0.3)
        assert app.NO_PLAYLISTS in a.p_state.cget("text"), a.p_state.cget("text")
        assert not a.pl_cb.winfo_ismapped()
        before = len(a.rows)
        a._download()
        assert len(a.rows) == before, "a playlist link was added"
        shot("35", "playlist-not-supported")
        # TikTok: a profile link is turned away; a video shows its upright picture whole
        a._set_url_text("https://www.tiktok.com/@street.food.diaries")
        a._start_fetch()
        settle(0.3)
        assert app.engine.MANY_VIDEOS in a.p_state.cget("text"), a.p_state.cget("text")
        shot("36", "tiktok-profile")
        import io
        tall = Image.new("RGB", (540, 960), "#2b1d3a")
        d = ImageDraw.Draw(tall)
        d.rectangle((0, 620, 540, 960), fill="#c45a2c")
        d.ellipse((170, 180, 370, 380), fill="#f0c75e")
        buf = io.BytesIO()
        tall.save(buf, "PNG")
        upright = app.engine.prepare_thumbnail(buf.getvalue(), size=(384, 216))
        tt = {"title": "Making hand-pulled noodles at a night market stall", "uploader": "street.food.diaries",
              "duration": 47, "is_playlist": False, "count": 1, "problem": None, "warnings": [], "table": "",
              "analysis": {"versions": [
                  {"label": "1080p · H.265 · ~9.8 MB", "vid": "h265_1080", "aid": None, "height": 1080, "fps": 30,
                   "family": "H.265", "hdr": "", "size": 9.8e6, "merge": None},
                  {"label": "1080p · H.264 · ~12.4 MB", "vid": "h264_1080", "aid": None, "height": 1080, "fps": 30,
                   "family": "H.264", "hdr": "", "size": 1.24e7, "merge": "mp4"},
                  {"label": "576p · H.264 · ~4.1 MB", "vid": "h264_540", "aid": None, "height": 576, "fps": 30,
                   "family": "H.264", "hdr": "", "size": 4.1e6, "merge": "mp4"}],
                  "max_height": 1080, "audio_kbps": 0, "families": [("H.265", 1080), ("H.264", 1080)]}}
        tturl = "https://www.tiktok.com/@street.food.diaries/video/7451234567890123456"
        a._set_url_text(tturl)
        a._last_text = tturl
        a._show_info(tturl, tt, upright)
        assert a.res_field.get() == "1080p" and a.fmt_field.get() == "MP4 · H.264", (a.res_field.get(),
                                                                                       a.fmt_field.get())
        ttrow = row("Making hand-pulled noodles at a night market stall",
                    app.engine.prepare_thumbnail(buf.getvalue()), 47, "~12.4 MB", status="downloading",
                    progress=0.3, speed="3.1 MB/s", eta=4)
        ttrow.job.url = tturl
        shot("37", "tiktok-preview")
        ttrow._menu()
        settle(0.3)
        labels = [b.cget("text") for b, _ in app.PopupMenu.current.rows]
        assert "Open in TikTok" in labels, labels
        app.PopupMenu.current.close()
        # Only a part of the video: the switch, the timeline, its times
        for r in list(a.rows.values()):
            a.rows.pop(r.job.id).destroy()
        fill_queue()
        a.sub_var.set(False)
        preview()
        with_pictures()
        T = a.timeline
        a._set_part_mode(True)
        settle(0.5)
        assert a.parts == [[0.0, 1124.0]] and "Whole video" in a.p_state.cget("text"), (a.parts, a.p_state.cget("text"))
        shot("40", "part-start")
        g = T._grip() // 2
        drag(T._x(0) - g, T._x(252) - g)
        drag(T._x(1124) + g, T._x(397) + g)
        assert abs(a.parts[0][0] - 252) <= 4 and abs(a.parts[0][1] - 397) <= 4, a.parts
        for which, text in (("in", "4:12"), ("out", "6:37")):
            a.time_vars[which].set(text)
            a._time_typed(which)
        assert a.parts == [[252, 397]] and "2:25 selected" in a.p_state.cget("text"), a.p_state.cget("text")
        T.choose("in")
        settle(0.4)
        assert a._frame_at == ("Start 4:12", 252), a._frame_at
        shot("41", "part-chosen")
        a._part_add()
        a._part_add()
        settle(0.4)
        assert len(a.parts) == 3 and a.part_del.winfo_ismapped()
        shot("42", "part-three")
        a._set_state("Added to the queue ✓", app.GREEN)  # everything stays as it was
        settle(0.2)
        shot("42b", "part-added")
        a._show_ready()
        a._set_mode("Audio")
        T.focus_get_safe = lambda: True  # as with the keyboard on the timeline
        T.draw()
        shot("43", "part-audio")
        del T.focus_get_safe
        a._set_mode("Video")
        a.geometry("1040x680")
        settle(0.6)
        shot("44", "part-small-window")
        a._part_remove()
        a._part_remove()
        settle(0.4)
        shot("44b", "part-small-window-one")
        x = T._x(a.parts[0][1]) + g  # no room for the picture: the frame floats while dragging
        drag(x, x + 60, up=False)
        settle(1.5)
        assert a._float.winfo_ismapped(), "no frame while dragging in a small window"
        shot("44d", "part-small-window-dragging")
        T.event_generate("<ButtonRelease-1>", x=x + 60, y=20)
        settle(1.6)
        assert not a._float.winfo_ismapped(), "the frame stayed after dragging"
        a._set_part_mode(False)
        settle(0.4)
        shot("44c", "whole-small-window")
        a.geometry("1320x840")
        settle(0.5)
        a._set_part_mode(True)  # read again as a video that no longer has the chosen part: Add waits
        before = a.info
        a.time_vars["in"].set("4:00")
        a.time_vars["out"].set("5:00")
        assert a._take_times()
        a._show_info(a.info_url, {**before, "duration": 30}, None)
        a._download()
        settle(0.4)
        shot("49", "part-gone-past-end")
        a._show_info(a.info_url, {**before, "live": True}, None)  # and as one that can't be cut at all
        settle(0.4)
        shot("49b", "part-gone-no-cut")
        a._switch_part(False)
        a._show_info(a.info_url, before, None)
        a.time_vars["in"].set("4:75")
        a._set_part_mode(True)
        a.time_vars["in"].set("4:75")
        a._time_typed("in")
        shot("45", "part-typed-wrong")
        preview()  # another video: whole again
        assert not a.part_on and a.parts == [] and a.part_switch.winfo_ismapped()
        a._set_part_mode(True)  # this one has no pictures
        a.time_vars["out"].set("10:00")
        a._time_typed("out")
        shot("46", "part-no-pictures")
        a._set_url_text(tturl)
        a._last_text = tturl
        a._show_info(tturl, tt, upright)
        with_pictures(47, 90, 160)
        for level in a.info["storyboard"].values():
            level.update(sheets(level["w"], level["h"], 2, 47))
        a._set_part_mode(True)
        a.time_vars["in"].set("0:12.4")
        a._time_typed("in")
        settle(0.4)
        shot("47", "part-tiktok")
        r1 = row("Night exterior lighting: three setups compared", picture("#1d3b2a", "#2f5d3a", 440), 145, "~26.0 MB",
                 opts=Options(out_dir=out_dir, format_id="137+140", merge="mp4", height=1080, family="H.264",
                              parts=[[252, 397]]), status="downloading", progress=0.35, eta=22)
        r2 = row("Interview tips for documentary producers", picture("#3a2f4d", "#6b4f3a", 120), 310, "~48.1 MB",
                 opts=Options(out_dir=out_dir, format_id="137+140", merge="mp4", height=1080, family="H.264",
                              parts=[[10, 60], [100, 200], [300, 460]]), status="downloading", progress=0.6, eta=31,
                 item=[2, 3])
        shot("48", "part-rows")
        r1._menu()
        settle(0.3)
        labels = [b.cget("text") for b, _ in app.PopupMenu.current.rows]
        assert "Pause" not in labels and "Cancel download" in labels, labels
        app.PopupMenu.current.close()
        for r in (r1, r2, ttrow):
            a.rows.pop(r.job.id, r).destroy()
        # Settings: always the highest quality, and the publish date in file names
        preview()
        assert a.res_field.get() == "1080p", a.res_field.get()
        a._gear_menu()
        settle(0.3)
        m = app.PopupMenu.current
        labels = [b.cget("text") for b, _ in m.rows]
        assert "Always pick the highest quality" in labels and "Put the publish date in file names" in labels
        hi = next(act for b, act in m.rows if b.cget("text") == "Always pick the highest quality")
        m._choose(None, hi)  # tick it: the menu stays open
        da = next(act for b, act in m.rows if b.cget("text") == "Put the publish date in file names")
        m._choose(None, da)
        settle(0.2)
        assert a.res_field.get() == "2160p", "highest quality should pick the 2160p version"
        assert a._collect_options().date_in_name and a.std_q == "Best available"
        shot("38", "menu-settings-ticked", m)
        m.close()
        a.best_var.set(False)
        a._best_changed()
        a.date_var.set(False)
        a._persist()
        assert a.res_field.get() == "1080p", a.res_field.get()
        a._refresh_tabs()
        a._set_url_text("")
        a._on_close()  # downloads are running: our own dialog, not a Windows box
        settle(0.6)  # past customtkinter's icon swap
        dlg = a._quit_dialog
        shot("04", "quit-dialog", dlg)
        shot("05", "quit-over-app")
        dlg.destroy()
        busy = [r for r in a.rows.values() if r.status == "downloading"]
        busy[0].update_state(status="processing")
        a._on_close()
        settle(0.6)
        dlg = a._quit_dialog
        shot("05b", "quit-dialog-finishing", dlg)
        dlg.destroy()
        busy[0].update_state(status="downloading")
        a._open_details()
        details = [w for w in a.winfo_children() if w.winfo_class() == "Toplevel" and w is not dlg][-1]
        settle(0.3)
        shot("06", "engine-checking", details)
        end = time.time() + 30
        while time.time() < end and "Checking" in details.winfo_children()[0].get("1.0", "end"):
            settle(0.2)
        shot("07", "engine-check", details)
        details.destroy()
        # Engine status in the footer and in About, in every state
        a._engine_checked("2099.1.1", None)
        assert a.engine_state == "available" and a.engine_latest == "2099.1.1"
        a._engine_checked(a.engine_installed, None)
        assert a.engine_state == "current"
        a._engine_checked(None, "no internet")
        assert a.engine_state == "offline"
        a._engine_updated(False, "network down", None)
        assert a.engine_state == "failed" and "network down" in a.engine_detail()[0]
        a._engine_updated(True, "", "2099.1.1")
        assert a.engine_state == "updated" and "2099.1.1" in a.foot_lbl.cget("text")
        a.engine_installed = "2026.10.26"
        a.foot_lbl.configure(text=f"YT Downloader v{app.APP_VERSION}  ·  yt-dlp 2026.10.26")
        a._app_checked(app.APP_VERSION, "https://github.com/x/y/releases/tag/v1", None)
        assert a.app_update == ("current",)
        a._app_checked(None, None, "no internet")
        assert a.app_update == ("offline",)
        a._app_checked("9.9.0", "https://github.com/alistotleLB/YT-Downloader/releases/tag/v9.9.0", None)
        assert a.app_update[0] == "available"
        a.engine_latest = "2026.11.30"
        a._set_engine("available")
        shot("19", "footer-update-available")
        a.open_about()
        about_shot("14", "about-update-available")
        # The installed app updates itself: downloading, couldn't download, ready, and What's new before it.
        app.INSTALLED = True
        a.app_release = {"setup_url": "https://github.com/alistotleLB/YT-Downloader/releases/download/v9.9.0/"
                                      "YT-Downloader-Setup.exe",
                         "notes": [("Faster lookups", "a video's versions appear about twice as fast."),
                                   ("Clearer errors", "when YouTube refuses a video, the row says why.")]}
        a._app_dl_event("downloading", "9.9.0", 0.42)
        about_shot("22", "about-app-downloading")
        a._app_dl_event("failed", "9.9.0", "timed out")
        about_shot("23", "about-app-download-failed")
        a._app_dl_event("ready", "9.9.0", "C:\\Nowhere\\YT-Downloader-Setup-9.9.0.exe")
        a._app_dl_event("downloading", "9.9.0", 0.9)  # a late progress tick must not undo "ready"
        assert a.app_dl[0] == "ready", a.app_dl
        assert a.about.app_upd_btn.cget("text") == "Restart to update"
        about_shot("24", "about-app-ready")
        shot("25", "footer-app-ready")
        before = set(a.about.winfo_children())
        a.show_update_notes()
        settle(0.4)
        notes = [w for w in a.about.winfo_children() if w not in before and isinstance(w, app.ConfirmDialog)]
        assert notes and "Faster lookups" in notes[0].body.cget("text"), "See what's new did not open"
        shot("26", "update-whats-new", notes[0])
        notes[0].destroy()
        a.restart_to_update()  # downloads are running: asks first, and says what really happens to them
        settle(0.6)
        ask = [w for w in a.winfo_children() if isinstance(w, app.ConfirmDialog)][-1]
        said = ask.body.cget("text")
        assert "paused" in said and "removed" not in said, said
        shot("39", "update-while-downloading", ask)
        ask.destroy()
        app.INSTALLED = False
        a.app_dl, a.app_release = ("idle",), {}
        a._set_engine("updating")
        about_shot("15", "about-updating")
        a._app_checked(app.APP_VERSION, "https://github.com/x/y", None)  # back to "newest version"
        a.engine_installed = "2026.11.30"
        a._set_engine("updated")
        about_shot("16", "about-updated")
        a._set_engine("failed", ("The update didn't work: Could not reach the package index.", app.RED))
        about_shot("16b", "about-update-failed")
        a.engine_latest = None
        a._set_engine("offline")
        about_shot("17", "about-offline")
        a.about._tour()  # "Take the tour again"
        settle(0.2)
        assert a._tour_step == 0 and not a.about.winfo_exists(), "replaying the tour from About failed"
        a.end_tour()
        a.open_about(whats_new=True)
        about_shot("18", "whats-new")
        assert a.about.close_btn.cget("text") == "Got it"
        a.about.destroy()
        blocked = os.path.join(os.environ["YTDL_TEST_DATA_DIR"], "Downloads")  # a file: no folder can be made in it
        open(blocked, "w").close()
        a.dir_var.set(os.path.join(blocked, "Videos"))
        a._open_dir()
        shot("08", "folder-error")
        a.geometry("1040x680")
        settle(0.3)
        a.list._parent_canvas.yview_moveto(0.35)
        shot("09", "small-window")
        # A long list: its pages
        a.geometry("1320x840")
        for n in range(64, 0, -1):
            row(f"Interview {n}: on set with the camera team", picture("#3a2f4d", "#6b4f3a", 60 + n * 7), 600 + n,
                status="done", progress=1.0, detail="Done · 1080p H.264 · 153.1 MB", size="153.1 MB",
                filepath=os.path.join(out_dir, "x.mp4"))
        settle(0.5)
        a.list._parent_canvas.yview_moveto(1.0)
        shot("50", "long-list-end")
        a._turn_page(1)
        settle(0.3)
        a.list._parent_canvas.yview_moveto(0.0)
        shot("50b", "long-list-second-page")
        # README pictures: a typical moment, and About with everything up to date
        a.geometry("1320x840")
        for jid in list(a.rows):
            a.rows.pop(jid).destroy()
        a.dir_var.set(out_dir)
        preview()
        row("Interview tips for documentary producers", picture("#3a2f4d", "#6b4f3a", 120), 845, status="done",
            progress=1.0, size="153.1 MB", filepath=out_dir)
        row("Location sound basics: lavalier placement", picture("#20364d", "#455a64", 300), 1386,
            status="done", progress=1.0, size="248.6 MB", filepath=out_dir)
        row("Drone shots: settings for golden hour", picture("#d98a4a", "#5a3a44", 260), 412, "~96.0 MB",
            status="queued")
        row("Colour grading a music video from start to finish", picture("#4d2020", "#a65d3a", 500), 2710,
            "~1.4 GB", opts=Options(out_dir=out_dir, format_id="313+251", height=2160, family="VP9"),
            status="downloading", progress=0.42, speed="6.8 MB/s", eta=72)
        row("Night exterior lighting: three setups compared", picture("#1d3b2a", "#2f5d3a", 440), 1124,
            "~201.3 MB", status="downloading", progress=0.68, speed="9.4 MB/s", eta=14)
        a.engine_installed = a.engine_latest = "2026.11.23"
        a.foot_lbl.configure(text=f"YT Downloader v{app.APP_VERSION}  ·  yt-dlp 2026.11.23")
        a._app_checked(app.APP_VERSION, "https://github.com/x/y", None)
        a._set_engine("current")
        a.dir_var.set(shown_folder)  # shown only; nothing is saved there
        settle(0.2)
        a.list._parent_canvas.yview_moveto(0.0)
        shot("20", "readme-main")
        a.open_about()
        about_shot("21", "readme-about")
        a.about.destroy()
    except _Done:
        pass
    except Exception:  # noqa: BLE001
        errors.append(traceback.format_exc())
    try:
        a.update()  # what is due now still counts, and closing too
        a.destroy()
        runner.threads_done([])
    except Exception:  # noqa: BLE001
        errors.append(traceback.format_exc())
    if errors:
        lines.append("ERRORS:\n" + "\n".join(errors))
    with open(report_path + ".part", "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    os.replace(report_path + ".part", report_path)  # all of it or nothing
    os._exit(0)


# --------------------------------------------------------------------------- #
# Inside, --exe: the real built exe, started three times
# --------------------------------------------------------------------------- #
def windows_of(pid) -> dict:
    """Visible top-level windows of a process on this desktop: {title: hwnd}."""
    found = {}

    @ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def each(h, _):
        p = W.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(p))
        if p.value == pid and u.IsWindowVisible(h):
            buf = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(h, buf, 256)
            found[buf.value] = h
        return True
    u.EnumWindows(each, 0)
    return found


def inside_exe(argv) -> int:
    import json
    import re

    report_path = argv[argv.index("--inside-exe") + 1]
    built = os.path.join(ROOT, "dist", "YT Downloader")  # never started or written: a copy of it is
    exe_dir = copy_built(built) if os.path.exists(os.path.join(built, "YT Downloader.exe")) else built
    exe = os.path.join(exe_dir, "YT Downloader.exe")
    lines, errors = [], []
    with open(os.path.join(ROOT, "app.py"), encoding="utf-8") as f:
        version = re.search(r'^APP_VERSION = "(.+?)"', f.read(), re.M).group(1)
    made = [os.path.join(exe_dir, n) for n in ("settings.json", "YT Downloader.log", "crash.log")]
    pids = []

    def run(name, title_start, wait=4.0):
        # The built app can't be told that this is a test: it is kept off the internet, and from the real settings.
        own = {**os.environ, **runner.offline(), "APPDATA": os.path.join(exe_dir, "appdata"),
               "LOCALAPPDATA": os.path.join(exe_dir, "appdata")}
        proc = subprocess.Popen([exe], cwd=exe_dir, env=own)
        pids.append(proc.pid)
        with open(report_path + ".pids", "w") as f:
            f.write(" ".join(map(str, pids)))
        try:
            end, hwnd = time.time() + 40, None
            while time.time() < end and hwnd is None:
                hwnd = next((h for t, h in windows_of(proc.pid).items() if t.startswith(title_start)), None)
                time.sleep(0.2)
            if hwnd is None:
                raise AssertionError(f"{name}: no window titled {title_start!r} (has {list(windows_of(proc.pid))})")
            time.sleep(wait)  # tour / What's new / engine check settle
            grab(hwnd, os.path.join(SHOTS_DIR, f"exe-{name}.png"))
            assert proc.poll() is None, f"{name}: the app ended by itself with code {proc.returncode}"
            lines.append(f"exe-{name}")
        finally:
            subprocess.run(["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True)
            proc.wait(10)
        with open(made[1], encoding="utf-8") as f:
            log = f.read().split("---- app start")[-1]
        assert "lookup #" not in log, "there is a link on the clipboard, which the built app picked up: copy something else and run this again"
        return log

    try:
        if not os.path.exists(exe):
            raise AssertionError("no exe: run build_exe.bat first")
        assert os.path.exists(os.path.join(exe_dir, "_internal", "CHANGELOG.md")), "CHANGELOG.md is not in the exe"
        log = run("01-fresh-install", "YT Downloader")
        assert f" v{version} " in log, f"the exe is not version {version}: rebuild it"
        assert "first-run screen: tour" in log, log
        log = run("02-second-start", "YT Downloader", wait=2.0)
        assert "first-run screen: none" in log, log
        with open(made[0], "w", encoding="utf-8") as f:
            json.dump({"version": 1, "tour_seen": True, "last_version_seen": "1.4.0"}, f)
        log = run("03-after-update", "What's new in YT Downloader")
        assert "first-run screen: whats_new" in log, log
        assert not os.path.exists(made[2]), "the exe wrote crash.log"
        logged = runner.app_errors(exe_dir)
        assert not logged, "the exe wrote errors into its log:\n" + "\n".join(logged)
    except Exception:  # noqa: BLE001
        errors.append(traceback.format_exc())
    finally:
        if exe_dir != built:
            remove_copy(exe_dir)
    nl = chr(10)
    if errors:
        lines.append("ERRORS:" + nl + nl.join(errors))
    with open(report_path + ".part", "w", encoding="utf-8") as f:
        f.write(nl.join(lines) + nl)
    os.replace(report_path + ".part", report_path)
    return 0


runner.extra(globals())
if __name__ == "__main__":
    if sys.argv[1:2] in (["--inside"], ["--inside-exe"]):  # only from watch(), which made the folders for it
        if not os.environ.get("YTDL_TEST_DATA_DIR") or "YTDL_TEST_SHOTS" not in os.environ:
            runner.refuse(f"{sys.argv[1]} is only for this program itself.")
        sys.exit(inside(sys.argv) if sys.argv[1] == "--inside" else inside_exe(sys.argv))
    sys.exit(outside(sys.argv[1:]))
