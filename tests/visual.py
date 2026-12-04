"""Screenshots of the real app, taken without ever interrupting whoever is using the PC.

    .venv\\Scripts\\python.exe tests\\visual.py              all screens -> dist\\visual\\NN-name.png
    .venv\\Scripts\\python.exe tests\\visual.py --only 03    one screen

How it stays quiet: the app runs on a separate, invisible Windows desktop, so its windows can never take
the keyboard or appear on screen. Pictures are taken with PrintWindow. The run fails if any window of ours
ever becomes the foreground window, or if a screen raises an error. Settings and log go to a temporary
folder (YTDL_TEST_DATA_DIR), never the real ones. No internet is used.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as W
import os
import subprocess
import sys
import tempfile
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = os.path.join(ROOT, "dist", "visual")
DESKTOP = "ytdl_quiet_test"

u = ctypes.windll.user32
k = ctypes.windll.kernel32


# --------------------------------------------------------------------------- #
# Outside: create the invisible desktop, run the inside part there, watch the foreground
# --------------------------------------------------------------------------- #
class _SI(ctypes.Structure):
    _fields_ = [("cb", W.DWORD), ("lpReserved", W.LPWSTR), ("lpDesktop", W.LPWSTR), ("lpTitle", W.LPWSTR),
                ("x", W.DWORD), ("y", W.DWORD), ("xs", W.DWORD), ("ys", W.DWORD), ("xc", W.DWORD),
                ("yc", W.DWORD), ("fill", W.DWORD), ("flags", W.DWORD), ("show", W.WORD), ("r2", W.WORD),
                ("r3", ctypes.c_void_p), ("hin", W.HANDLE), ("hout", W.HANDLE), ("herr", W.HANDLE)]


class _PI(ctypes.Structure):
    _fields_ = [("hp", W.HANDLE), ("ht", W.HANDLE), ("pid", W.DWORD), ("tid", W.DWORD)]


def outside(argv) -> int:
    os.makedirs(OUT, exist_ok=True)
    u.CreateDesktopW.restype = W.HANDLE
    hdesk = u.CreateDesktopW(DESKTOP, None, None, 0, 0x10000000, None)
    if not hdesk:
        print("Could not create the hidden desktop:", ctypes.GetLastError())
        return 1
    data = tempfile.mkdtemp(prefix="ytdl_visual_")
    env = dict(os.environ, YTDL_TEST_DATA_DIR=data)
    block = "".join(f"{a}={b}\0" for a, b in env.items()) + "\0"
    si = _SI()
    si.cb = ctypes.sizeof(_SI)
    si.lpDesktop = DESKTOP
    pi = _PI()
    report = os.path.join(data, "report.txt")
    cmd = subprocess.list2cmdline([sys.executable, "-I", os.path.abspath(__file__), "--inside", report] + argv)
    t0 = time.time()
    ok = k.CreateProcessW(None, ctypes.create_unicode_buffer(cmd), None, None, False,
                          0x08000000 | 0x00000400, ctypes.create_unicode_buffer(block), ROOT,
                          ctypes.byref(si), ctypes.byref(pi))  # CREATE_NO_WINDOW | CREATE_UNICODE_ENVIRONMENT
    if not ok:
        print("Could not start the app on the hidden desktop:", ctypes.GetLastError())
        return 1
    stolen = []
    while k.WaitForSingleObject(pi.hp, 5) == 0x102:  # still running
        h = u.GetForegroundWindow()
        pid = W.DWORD()
        u.GetWindowThreadProcessId(h, ctypes.byref(pid))
        if pid.value == pi.pid and not stolen:
            stolen.append(time.time() - t0)
        if time.time() - t0 > 180:
            k.TerminateProcess(pi.hp, 1)
            print("Timed out")
            break
    code = W.DWORD()
    k.GetExitCodeProcess(pi.hp, ctypes.byref(code))
    k.CloseHandle(pi.hp)
    k.CloseHandle(pi.ht)
    u.CloseDesktop(hdesk)
    text = open(report, encoding="utf-8").read() if os.path.exists(report) else "(no report)"
    import shutil
    shutil.rmtree(data, ignore_errors=True)  # test settings, log and report
    print(text.rstrip())
    print(f"Screens saved to {OUT}  ({time.time() - t0:.1f} s)")
    print("Foreground: " + ("TAKEN by the test app after %.1f s" % stolen[0] if stolen else "never taken (quiet)"))
    return 1 if stolen or code.value != 0 or "ERRORS" in text else 0


# --------------------------------------------------------------------------- #
# Inside (on the hidden desktop): drive the real app into each screen and capture it
# --------------------------------------------------------------------------- #
def grab(win, path):
    from PIL import Image

    g = ctypes.windll.gdi32
    hwnd = int(win.wm_frame(), 16)
    r = W.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    w, h = r.right - r.left, r.bottom - r.top
    hdc = u.GetWindowDC(hwnd)
    mdc = g.CreateCompatibleDC(hdc)
    bmp = g.CreateCompatibleBitmap(hdc, w, h)
    g.SelectObject(mdc, bmp)
    u.PrintWindow(hwnd, mdc, 2)  # PW_RENDERFULLCONTENT

    class BIH(ctypes.Structure):
        _fields_ = [("s", W.DWORD), ("w", W.LONG), ("h", W.LONG), ("p", W.WORD), ("b", W.WORD),
                    ("c", W.DWORD), ("x1", W.DWORD), ("x2", W.LONG), ("x3", W.LONG), ("x4", W.DWORD),
                    ("x5", W.DWORD)]
    bi = BIH(ctypes.sizeof(BIH), w, -h, 1, 32, 0, 0, 0, 0, 0, 0)
    buf = ctypes.create_string_buffer(w * h * 4)
    g.GetDIBits(mdc, bmp, 0, h, buf, ctypes.byref(bi), 0)
    g.DeleteObject(bmp)
    g.DeleteDC(mdc)
    u.ReleaseDC(hwnd, hdc)
    Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1).convert("RGB").save(path)


def inside(argv) -> int:
    report_path = argv[argv.index("--inside") + 1]
    only = argv[argv.index("--only") + 1] if "--only" in argv else None
    sys.path.insert(0, ROOT)
    lines, errors = [], []
    import app
    from engine import Job, Options
    from PIL import Image, ImageDraw

    a = app.App()
    a.unbind("<FocusIn>")  # don't pick up whatever link is on the real clipboard
    a.report_callback_exception = lambda *e: errors.append("".join(traceback.format_exception(*e)))
    a.geometry("940x800+20+20")
    out_dir = os.path.join(os.environ.get("YTDL_TEST_DATA_DIR") or tempfile.gettempdir(), "downloads")

    def settle(sec=0.4):
        end = time.time() + sec
        while time.time() < end:
            a.update()
            time.sleep(0.02)

    def row(title, **state):
        job = Job(a.next_id, "https://www.youtube.com/watch?v=dQw4w9WgXcQ", Options(out_dir=out_dir),
                  title=title, cancel=threading.Event())
        a.next_id += 1
        a.empty.grid_remove()
        r = app.Row(a.list, job, a._cancel_row, a._retry_row)
        r.grid(row=a._next_grid_row(), column=0, sticky="ew", padx=6, pady=(0, 8))
        a.rows[job.id] = r
        r.update_state(**state)
        return r

    def preview():
        im = Image.new("RGB", (640, 360), "#1d3b2a")
        d = ImageDraw.Draw(im)
        d.rectangle((0, 250, 640, 360), fill="#2f5d3a")
        d.ellipse((440, 40, 540, 140), fill="#e8c35a")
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
        a._last_text = url  # no lookup
        a._show_info(url, info, im)

    def fill_queue():
        row("Night exterior lighting: three setups compared", status="downloading", progress=0.42,
            detail="1080p H.264 · video · 42% · 6.8 MB/s · ETA 0:21 · 201.3 MB")
        row("Interview tips for documentary producers", status="done", progress=1.0,
            detail="Done · 1080p H.264 · 153.1 MB", filepath=out_dir)
        row("Location sound basics (full course)", status="done", progress=1.0,
            detail="Done · 48 of 50 videos · 2 unavailable", filepath=out_dir)
        row("Colour grading a music video from start to finish", status="done", progress=1.0,
            detail="Already in folder · 2160p VP9 · 1.4 GB", filepath=out_dir)
        row("Members-only behind the scenes", status="error",
            detail="Join this channel to get access to members-only content  → Pick your browser in "
                   "“Sign-in from” below the options and try again.")
        row("A very long title that keeps going to check how the queue row copes when a channel writes "
            "an entire sentence as the name of its video", status="cancelled", detail="Cancelled")
        row("Drone shots: settings for golden hour", status="queued", detail="Waiting in queue…")

    def shot(num, name, win=None):
        if only and only != num:
            return
        settle()
        path = os.path.join(OUT, f"{num}-{name}.png")
        grab(win or a, path)
        lines.append(f"{num}-{name}")

    try:
        settle(0.8)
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
        a._on_close()  # downloads are running: our own dialog, not a Windows box
        settle(0.6)  # past customtkinter's icon swap
        dlg = a._quit_dialog
        shot("04", "quit-dialog", dlg)
        shot("05", "quit-over-app")
        dlg.destroy()
        a._open_details()
        details = [w for w in a.winfo_children() if w.winfo_class() == "Toplevel" and w is not dlg][-1]
        settle(0.3)
        shot("06", "engine-checking", details)
        end = time.time() + 30
        while time.time() < end and "Checking" in details.winfo_children()[0].get("1.0", "end"):
            settle(0.2)
        shot("07", "engine-check", details)
        details.destroy()
        a.dir_var.set("Q:\\Nowhere\\Downloads")
        a._open_dir()
        shot("08", "folder-error")
        a.geometry("820x700")
        settle(0.3)
        a.list._parent_canvas.yview_moveto(0.35)
        shot("09", "small-window")
    except Exception:  # noqa: BLE001
        errors.append(traceback.format_exc())
    if errors:
        lines.append("ERRORS:\n" + "\n".join(errors))
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    a.destroy()
    os._exit(0)


if __name__ == "__main__":
    if "--inside" in sys.argv:
        sys.exit(inside(sys.argv))
    sys.exit(outside(sys.argv[1:]))
