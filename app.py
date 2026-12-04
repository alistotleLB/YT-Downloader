"""YT Downloader — paste a link, pick a quality, download. Powered by yt-dlp."""
from __future__ import annotations

APP_VERSION = "1.4.0"  # the one place the version is written

import json
import os
import queue
import shutil
import subprocess
import sys
import threading
import time
import traceback
from tkinter import filedialog

for _stream in ("stdout", "stderr"):
    if getattr(sys, _stream) is None:  # pythonw.exe
        setattr(sys, _stream, open(os.devnull, "w"))
if sys.stdin is None:
    sys.stdin = open(os.devnull)

if __name__ == "__main__" and ("--probe" in sys.argv or "--job" in sys.argv):
    # Helper process for a lookup (--probe) or a download (--job): no window, just do the work and exit.
    import engine as _engine

    if "--probe" in sys.argv:
        _engine.probe_main(sys.argv)
    else:
        _engine.job_main(sys.argv)
    sys.exit(0)

import logging
import logging.handlers
import tempfile

import customtkinter as ctk
import yt_dlp
from PIL import Image

import engine
from engine import Job, Options

LOOKUP_TIMEOUT = 60  # seconds before a lookup is abandoned
SETTINGS_VERSION = 1
BUSY = ("queued", "fetching", "downloading", "processing")

# --------------------------------------------------------------------------- #
# Look & feel
# --------------------------------------------------------------------------- #
BG = "#0E1016"
CARD = "#161A24"
CARD2 = "#1C2130"
BORDER = "#262C3C"
TEXT = "#E8EBF4"
MUTED = "#8B93A8"
ACCENT = "#5B8CFF"
ACCENT_HOVER = "#4A78E6"
GREEN = "#3DDC97"
AMBER = "#FFB454"
RED = "#FF6B6B"

FONT = "Segoe UI"


def font(size=13, weight="normal"):
    return ctk.CTkFont(family=FONT, size=size, weight=weight)


APP_DIR = engine.app_dir()
# Test-only switch (ignored in the built .exe): keep settings and log in a test folder, not the real ones.
_TEST_DATA = os.environ.get("YTDL_TEST_DATA_DIR") if not getattr(sys, "frozen", False) else None
DATA_DIR = _TEST_DATA or APP_DIR
SETTINGS_PATH = os.path.join(DATA_DIR, "settings.json")
ICON_PATH = os.path.join(getattr(sys, "_MEIPASS", APP_DIR), "assets", "icon.ico")


def _setup_log() -> logging.Logger:
    log = logging.getLogger("ytdl")
    log.setLevel(logging.INFO)
    for folder in (DATA_DIR, tempfile.gettempdir()):
        try:
            h = logging.handlers.RotatingFileHandler(os.path.join(folder, "YT Downloader.log"),
                                                     maxBytes=1_000_000, backupCount=1, encoding="utf-8")
            h.setFormatter(logging.Formatter("%(asctime)s  %(levelname)-7s %(message)s"))
            log.addHandler(h)
            log.info("---- app start v%s (yt-dlp %s, python %s)", APP_VERSION, yt_dlp.version.__version__,
                     sys.version.split()[0])
            return log
        except Exception:
            continue
    return log


LOG = _setup_log()


def default_download_dir() -> str:
    return os.path.join(os.path.expanduser("~"), "Downloads", "YT Downloader")


def load_settings() -> dict:
    """Every value is checked again where it's used, so a damaged or older file just falls back to defaults."""
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except Exception:  # noqa: BLE001
        LOG.warning("settings.json could not be read; using defaults")
        return {}
    return data if isinstance(data, dict) else {}


def save_settings(data: dict) -> None:
    """Write to a temporary file first, then swap it in, so a crash mid-save can't wipe the settings."""
    tmp = SETTINGS_PATH + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": SETTINGS_VERSION, **data}, f, indent=2)
        os.replace(tmp, SETTINGS_PATH)
    except Exception:  # noqa: BLE001
        LOG.warning("settings could not be saved:\n%s", traceback.format_exc())


def reveal(path: str) -> None:
    """Open the file's folder in Explorer (selecting the file when possible)."""
    try:
        if sys.platform == "win32":
            if os.path.isfile(path):
                subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
            else:
                os.startfile(path if os.path.isdir(path) else os.path.dirname(path))  # noqa: S606
        else:
            subprocess.Popen(["xdg-open", path if os.path.isdir(path) else os.path.dirname(path)])
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# Queue row
# --------------------------------------------------------------------------- #
STATUS_COLOR = {
    "queued": MUTED,
    "fetching": ACCENT,
    "downloading": ACCENT,
    "processing": AMBER,
    "done": GREEN,
    "error": RED,
    "cancelled": MUTED,
}


class Row(ctk.CTkFrame):
    def __init__(self, master, job: Job, on_cancel, on_retry):
        super().__init__(master, fg_color=CARD2, corner_radius=12)
        self.job = job
        self.status = "queued"
        self.filepath = None
        self._on_cancel = on_cancel
        self._on_retry = on_retry
        self.grid_columnconfigure(0, weight=1)

        self.title_lbl = ctk.CTkLabel(self, text=self._short(job.title or job.url), font=font(13, "bold"),
                                      text_color=TEXT, anchor="w", justify="left")
        self.title_lbl.grid(row=0, column=0, sticky="ew", padx=(14, 8), pady=(10, 0))

        self.btn = ctk.CTkButton(self, text="Cancel", width=92, height=28, font=font(12),
                                 fg_color="transparent", border_width=1, border_color=BORDER,
                                 hover_color=BORDER, text_color=TEXT, command=self._click)
        self.btn.grid(row=0, column=1, rowspan=2, padx=(0, 12), pady=10, sticky="e")

        # wraplength fits the smallest window (820 px), so a long error is never cut off
        self.detail = ctk.CTkLabel(self, text="Waiting in queue…", font=font(12), text_color=MUTED,
                                   anchor="w", justify="left", wraplength=560)
        self.detail.grid(row=1, column=0, sticky="ew", padx=(14, 8), pady=(0, 2))

        self.bar = ctk.CTkProgressBar(self, height=6, corner_radius=3, fg_color=BORDER, progress_color=ACCENT)
        self.bar.set(0)
        self.bar.grid(row=2, column=0, columnspan=2, sticky="ew", padx=14, pady=(2, 12))

    @staticmethod
    def _short(s: str, n: int = 88) -> str:
        return s if len(s) <= n else s[: n - 1] + "…"

    def _click(self):
        if self.status in ("queued", "fetching", "downloading", "processing"):
            self._on_cancel(self)
        elif self.status == "done" and self.filepath:
            reveal(self.filepath)
        elif self.status in ("error", "cancelled"):
            self._on_retry(self)

    def update_state(self, **f):
        if "title" in f and f["title"]:
            self.job.title = f["title"]
            self.title_lbl.configure(text=self._short(f["title"]))
        if "filepath" in f:
            self.filepath = f["filepath"]
        if "status" in f:
            self.status = f["status"]
            color = STATUS_COLOR.get(self.status, ACCENT)
            self.bar.configure(progress_color=color)
            if self.status in ("done", "processing"):
                self.bar.set(1.0)
            if self.status in ("fetching",):
                self.bar.set(0)
            self.btn.configure(
                text={"done": "Show file", "error": "Retry", "cancelled": "Retry"}.get(self.status, "Cancel")
            )
        if "progress" in f and self.status == "downloading":
            self.bar.set(max(0.0, min(1.0, f["progress"])))
        if "detail" in f:
            self.detail.configure(text=f["detail"], text_color=STATUS_COLOR.get(self.status, MUTED))


# --------------------------------------------------------------------------- #
# The app's own dialog (never a Windows message box)
# --------------------------------------------------------------------------- #
def brand_window(win) -> None:
    """Give a pop-up window the app's icon. customtkinter puts its own icon on new windows after about
    200 ms, so set ours just after that."""
    def apply():
        try:
            win.iconbitmap(ICON_PATH)
        except Exception:  # noqa: BLE001 - icon missing: keep the default
            pass
    win.after(260, apply)


class ConfirmDialog(ctk.CTkToplevel):
    """A yes/no question in the app's look. The safe choice is the default: Enter and Esc pick it."""

    def __init__(self, master, title, body, keep_text, confirm_text, on_confirm):
        super().__init__(master, fg_color=CARD)
        self.title("YT Downloader")
        brand_window(self)
        self.resizable(False, False)
        self.transient(master)
        self._on_confirm = on_confirm
        wrap = ctk.CTkFrame(self, fg_color="transparent")
        wrap.pack(fill="both", expand=True, padx=24, pady=(20, 18))
        ctk.CTkLabel(wrap, text=title, font=font(16, "bold"), text_color=TEXT, anchor="w").pack(fill="x")
        self.body = ctk.CTkLabel(wrap, text=body, font=font(13), text_color=TEXT, anchor="w", justify="left",
                                 wraplength=380)
        self.body.pack(fill="x", pady=(8, 20))
        btns = ctk.CTkFrame(wrap, fg_color="transparent")
        btns.pack(fill="x")
        self.confirm_btn = ctk.CTkButton(btns, text=confirm_text, width=120, height=34, corner_radius=10,
                                         font=font(13), fg_color="transparent", border_width=1,
                                         border_color=BORDER, hover_color=BORDER, text_color=TEXT,
                                         command=self._confirm)
        self.confirm_btn.pack(side="right")
        self.keep_btn = ctk.CTkButton(btns, text=keep_text, width=150, height=34, corner_radius=10,
                                      font=font(13, "bold"), fg_color=ACCENT, hover_color=ACCENT_HOVER,
                                      text_color="white", command=self.destroy)
        self.keep_btn.pack(side="right", padx=(0, 8))
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Return>", lambda e: self.destroy())
        self.protocol("WM_DELETE_WINDOW", self.destroy)
        self.update_idletasks()
        x = master.winfo_rootx() + (master.winfo_width() - self.winfo_reqwidth()) // 2
        y = master.winfo_rooty() + (master.winfo_height() - self.winfo_reqheight()) // 3
        self.geometry(f"+{max(0, x)}+{max(0, y)}")
        self.after(60, self._take_focus)

    def _take_focus(self):
        try:
            self.lift()
            self.grab_set()
            self.focus_force()
        except Exception:  # noqa: BLE001 - window already closed
            pass

    def _confirm(self):
        try:
            self.grab_release()
        except Exception:  # noqa: BLE001
            pass
        self.destroy()
        self._on_confirm()


# --------------------------------------------------------------------------- #
# Main window
# --------------------------------------------------------------------------- #
class _LookupFailed(Exception):
    pass


class _Superseded(Exception):
    pass


class App(ctk.CTk):
    def __init__(self):
        super().__init__(fg_color=BG)
        ctk.set_appearance_mode("dark")
        self.title(f"YT Downloader {APP_VERSION}")
        self.geometry("940x800")
        self.minsize(820, 700)
        try:
            self.iconbitmap(ICON_PATH)
        except Exception:
            pass

        self.settings = load_settings()
        self.events: "queue.Queue" = queue.Queue()
        self.jobq: "queue.Queue" = queue.Queue()
        self.rows: dict[int, Row] = {}
        self.next_id = 1
        self.fetch_token = 0
        self.info = None  # last preview info
        self.info_url = None
        self._debounce = None
        self._last_clip = None
        self._thumb_ref = None
        self.versions = None  # label -> version dict, once the real list is known
        self.std_q = "1080p"
        self.last_report = None

        self._probes: dict = {}  # token -> running lookup process
        self._probe_lock = threading.Lock()
        self.active = None  # engine.JobProcess of the download running now
        self._closing = False
        self.report_callback_exception = self._tk_error
        threading.excepthook = lambda a: LOG.error("thread error:\n%s", "".join(
            traceback.format_exception(a.exc_type, a.exc_value, a.exc_traceback)))

        self._build()
        self._load_settings_into_ui()

        threading.Thread(target=self._worker, daemon=True).start()
        self.after(100, self._poll)
        self.bind("<FocusIn>", self._on_focus)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------------------------------------------------------------- UI --- #
    def _card(self, parent, **kw):
        return ctk.CTkFrame(parent, fg_color=CARD, corner_radius=16, border_width=1, border_color=BORDER, **kw)

    def _build(self):
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(4, weight=1)

        # Header
        head = ctk.CTkFrame(self, fg_color="transparent")
        head.grid(row=0, column=0, sticky="ew", padx=24, pady=(20, 10))
        head.grid_columnconfigure(1, weight=1)
        badge = ctk.CTkLabel(head, text="⬇", width=44, height=44, corner_radius=12, fg_color=ACCENT,
                             text_color="white", font=font(22, "bold"))
        badge.grid(row=0, column=0, rowspan=2, padx=(0, 14))
        ctk.CTkLabel(head, text="YT Downloader", font=font(24, "bold"), text_color=TEXT, anchor="w").grid(
            row=0, column=1, sticky="w")
        ctk.CTkLabel(head, text="Paste a link, pick a quality, download. Only download videos you have the right to save.",
                     font=font(12), text_color=MUTED, anchor="w").grid(row=1, column=1, sticky="w")

        # URL + preview card
        top = self._card(self)
        top.grid(row=1, column=0, sticky="ew", padx=24, pady=(4, 10))
        top.grid_columnconfigure(0, weight=1)

        urlrow = ctk.CTkFrame(top, fg_color="transparent")
        urlrow.grid(row=0, column=0, sticky="ew", padx=16, pady=(16, 10))
        urlrow.grid_columnconfigure(0, weight=1)
        self._last_text = ""
        self.url_entry = ctk.CTkEntry(urlrow, height=44, corner_radius=10,
                                      placeholder_text="Paste a YouTube link here…  (Ctrl+V)",
                                      font=font(14), fg_color=BG, border_color=BORDER, text_color=TEXT)
        self.url_entry.grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(urlrow, text="Paste", width=84, height=44, corner_radius=10, font=font(13, "bold"),
                      fg_color=CARD2, hover_color=BORDER, text_color=TEXT, command=self._paste).grid(
            row=0, column=1, padx=(8, 0))
        ctk.CTkButton(urlrow, text="✕", width=44, height=44, corner_radius=10, font=font(14),
                      fg_color=CARD2, hover_color=BORDER, text_color=MUTED, command=self._clear_url).grid(
            row=0, column=2, padx=(8, 0))
        self.url_entry.bind("<Return>", lambda e: self._download())

        prev = ctk.CTkFrame(top, fg_color=CARD2, corner_radius=12)
        prev.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 16))
        prev.grid_columnconfigure(1, weight=1)
        self.thumb = ctk.CTkLabel(prev, text="No preview", width=192, height=108, corner_radius=8,
                                  fg_color=BG, text_color=MUTED, font=font(12))
        self.thumb.grid(row=0, column=0, rowspan=4, padx=12, pady=12)
        # A permanent blank image: the label always holds a live image, never "none"
        # (clearing a CTkLabel image leaves Tk pointing at a deleted image -> errors).
        _blank = Image.new("RGB", (192, 108), BG)
        self._blank_img = ctk.CTkImage(light_image=_blank, dark_image=_blank, size=(192, 108))
        self._old_thumbs: list = []
        self.thumb.configure(image=self._blank_img, text="No preview", compound="center")
        self.p_title = ctk.CTkLabel(prev, text="Paste a link to see the video here", font=font(15, "bold"),
                                    text_color=TEXT, anchor="w", justify="left", wraplength=500)
        self.p_title.grid(row=0, column=1, sticky="sw", padx=(4, 12), pady=(14, 0))
        self.p_meta = ctk.CTkLabel(prev, text="", font=font(12), text_color=MUTED, anchor="w")
        self.p_meta.grid(row=1, column=1, sticky="nw", padx=(4, 12))
        self.p_state = ctk.CTkLabel(prev, text="", font=font(12), text_color=ACCENT, anchor="w",
                                    justify="left", wraplength=500)
        self.p_state.grid(row=2, column=1, sticky="nw", padx=(4, 12), pady=(0, 2))
        self.p_avail = ctk.CTkLabel(prev, text="", font=font(12), text_color=MUTED, anchor="w",
                                    justify="left", wraplength=500)
        self.p_avail.grid(row=3, column=1, sticky="nw", padx=(4, 12), pady=(0, 12))
        ctk.CTkButton(prev, text="All versions…", width=104, height=28, corner_radius=8, font=font(12),
                      fg_color=BG, hover_color=BORDER, text_color=TEXT, command=self._open_details).grid(
            row=0, column=2, padx=12, pady=12, sticky="ne")
        self.retry_btn = ctk.CTkButton(prev, text="↻ Retry lookup", width=104, height=28, corner_radius=8,
                                       font=font(12), fg_color=BG, hover_color=BORDER, text_color=AMBER,
                                       command=self._schedule_fetch_now)
        self.retry_btn.grid(row=1, column=2, padx=12, sticky="ne")
        self.retry_btn.grid_remove()

        # Options card
        opt = self._card(self)
        opt.grid(row=2, column=0, sticky="ew", padx=24, pady=(0, 10))
        opt.grid_columnconfigure(1, weight=1)

        self.mode_var = ctk.StringVar(value="Video")
        self.mode_btn = ctk.CTkSegmentedButton(
            opt, values=["Video", "Audio"], variable=self.mode_var, command=lambda _v: self._mode_changed(),
            height=36, font=font(13, "bold"), fg_color=BG, selected_color=ACCENT,
            selected_hover_color=ACCENT_HOVER, unselected_color=BG, unselected_hover_color=CARD2)
        self.mode_btn.grid(row=0, column=0, padx=16, pady=16, sticky="w")

        holder = ctk.CTkFrame(opt, fg_color="transparent")
        holder.grid(row=0, column=1, sticky="ew", padx=(0, 16), pady=16)

        self.q_var = ctk.StringVar(value="1080p")
        self.c_var = ctk.StringVar(value=list(engine.CODECS)[0])
        self.af_var = ctk.StringVar(value="mp3")
        self.ab_var = ctk.StringVar(value="320")

        def menu(parent, var, values, width, command=None):
            return ctk.CTkOptionMenu(parent, variable=var, values=values, width=width, height=34,
                                     font=font(12), dropdown_font=font(12), fg_color=BG, button_color=CARD2,
                                     button_hover_color=BORDER, dropdown_fg_color=CARD2,
                                     dropdown_hover_color=BORDER, text_color=TEXT, command=command)

        self.video_opts = ctk.CTkFrame(holder, fg_color="transparent")
        self.q_lbl = ctk.CTkLabel(self.video_opts, text="Quality", font=font(12), text_color=MUTED)
        self.q_lbl.pack(side="left", padx=(0, 6))
        self.q_menu = menu(self.video_opts, self.q_var, list(engine.QUALITIES), 130)
        self.q_menu.pack(side="left", padx=(0, 16))
        self.c_lbl = ctk.CTkLabel(self.video_opts, text="Format", font=font(12), text_color=MUTED)
        self.c_lbl.pack(side="left", padx=(0, 6))
        self.c_menu = menu(self.video_opts, self.c_var, list(engine.CODECS), 250)
        self.c_menu.pack(side="left")

        self.audio_opts = ctk.CTkFrame(holder, fg_color="transparent")
        ctk.CTkLabel(self.audio_opts, text="Format", font=font(12), text_color=MUTED).pack(side="left", padx=(0, 6))
        menu(self.audio_opts, self.af_var, engine.AUDIO_FORMATS, 90).pack(side="left", padx=(0, 16))
        ctk.CTkLabel(self.audio_opts, text="Bitrate (kbps)", font=font(12), text_color=MUTED).pack(
            side="left", padx=(0, 6))
        menu(self.audio_opts, self.ab_var, engine.AUDIO_BITRATES, 90).pack(side="left")
        self.video_opts.pack(anchor="w")

        row2 = ctk.CTkFrame(opt, fg_color="transparent")
        row2.grid(row=1, column=0, columnspan=2, sticky="ew", padx=16, pady=(0, 14))
        self.pl_var = ctk.BooleanVar(value=False)
        self.sub_var = ctk.BooleanVar(value=False)
        cb = dict(font=font(12), text_color=TEXT, fg_color=ACCENT, hover_color=ACCENT_HOVER, border_color=MUTED,
                  checkbox_width=18, checkbox_height=18)
        ctk.CTkCheckBox(row2, text="Whole playlist (when the link has one)", variable=self.pl_var,
                        command=self._schedule_fetch_now, **cb).pack(side="left", padx=(0, 20))
        self.sub_cb = ctk.CTkCheckBox(row2, text="Subtitles (English + Arabic → .srt)", variable=self.sub_var, **cb)
        self.sub_cb.pack(side="left", padx=(0, 20))
        ctk.CTkLabel(row2, text="Sign-in from", font=font(12), text_color=MUTED).pack(side="left", padx=(0, 6))
        self.ck_var = ctk.StringVar(value="None")
        # A different sign-in can unlock more versions, so look the video up again.
        menu(row2, self.ck_var, engine.COOKIE_BROWSERS, 100,
             command=lambda _v: self._url_text().strip() and self._schedule_fetch_now()).pack(side="left")

        # Save row + download button
        save = ctk.CTkFrame(self, fg_color="transparent")
        save.grid(row=3, column=0, sticky="ew", padx=24, pady=(0, 10))
        save.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(save, text="Save to", font=font(12), text_color=MUTED).grid(row=0, column=0, padx=(2, 8))
        self.dir_var = ctk.StringVar(value=default_download_dir())
        ctk.CTkEntry(save, textvariable=self.dir_var, height=38, corner_radius=10, font=font(12),
                     fg_color=CARD, border_color=BORDER, text_color=TEXT).grid(row=0, column=1, sticky="ew")
        ctk.CTkButton(save, text="Browse…", width=90, height=38, corner_radius=10, font=font(12),
                      fg_color=CARD2, hover_color=BORDER, text_color=TEXT, command=self._browse).grid(
            row=0, column=2, padx=(8, 0))
        ctk.CTkButton(save, text="Open folder", width=100, height=38, corner_radius=10, font=font(12),
                      fg_color=CARD2, hover_color=BORDER, text_color=TEXT, command=self._open_dir).grid(
            row=0, column=3, padx=(8, 8))
        self.dl_btn = ctk.CTkButton(save, text="Download", width=150, height=38, corner_radius=10,
                                    font=font(14, "bold"), fg_color=ACCENT, hover_color=ACCENT_HOVER,
                                    text_color="white", command=self._download)
        self.dl_btn.grid(row=0, column=4)

        # Queue
        qwrap = self._card(self)
        qwrap.grid(row=4, column=0, sticky="nsew", padx=24, pady=(0, 6))
        qwrap.grid_columnconfigure(0, weight=1)
        qwrap.grid_rowconfigure(1, weight=1)
        qh = ctk.CTkFrame(qwrap, fg_color="transparent")
        qh.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 0))
        qh.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(qh, text="Downloads", font=font(15, "bold"), text_color=TEXT, anchor="w").grid(
            row=0, column=0, sticky="w")
        ctk.CTkButton(qh, text="Clear finished", width=110, height=26, font=font(12), corner_radius=8,
                      fg_color="transparent", hover_color=BORDER, text_color=MUTED,
                      command=self._clear_finished).grid(row=0, column=1)
        self.list = ctk.CTkScrollableFrame(qwrap, fg_color="transparent")
        self.list.grid(row=1, column=0, sticky="nsew", padx=8, pady=(4, 8))
        self.list.grid_columnconfigure(0, weight=1)
        self.empty = ctk.CTkLabel(self.list, text="Nothing yet — downloads you start will show up here.",
                                  font=font(12), text_color=MUTED)
        self.empty.grid(row=0, column=0, pady=40)

        # Footer
        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.grid(row=5, column=0, sticky="ew", padx=24, pady=(0, 12))
        foot.grid_columnconfigure(0, weight=1)
        self.foot_lbl = ctk.CTkLabel(foot, text=f"YT Downloader v{APP_VERSION}  ·  yt-dlp {yt_dlp.version.__version__}", font=font(11),
                                     text_color=MUTED, anchor="w")
        self.foot_lbl.grid(row=0, column=0, sticky="w")
        ctk.CTkButton(foot, text="Engine check", width=100, height=26, font=font(11), corner_radius=8,
                      fg_color="transparent", hover_color=BORDER, text_color=MUTED,
                      command=self._open_details).grid(row=0, column=1)
        self.upd_btn = ctk.CTkButton(foot, text="Update downloader engine", width=170, height=26, font=font(11),
                                     corner_radius=8, fg_color="transparent", hover_color=BORDER,
                                     text_color=MUTED, command=self._update_engine)
        self.upd_btn.grid(row=0, column=2)
        if not engine.find_deno() and not shutil.which("node"):
            self.foot_lbl.configure(
                text="⚠ No JavaScript runtime found — YouTube quality will be limited. Click “Engine check”.",
                text_color=AMBER)
        if getattr(sys, "frozen", False):
            self.upd_btn.configure(state="disabled", text="Rebuild exe to update engine")

    # ---------------------------------------------------------- settings --- #
    def _load_settings_into_ui(self):
        s = self.settings
        self.dir_var.set(s.get("out_dir") or default_download_dir())
        if s.get("mode") in ("Video", "Audio"):
            self.mode_var.set(s["mode"])
        if s.get("quality") in engine.QUALITIES:
            self.q_var.set(s["quality"])
            self.std_q = s["quality"]
        if s.get("codec") in engine.CODECS:
            self.c_var.set(s["codec"])
        if s.get("audio_format") in engine.AUDIO_FORMATS:
            self.af_var.set(s["audio_format"])
        if s.get("audio_bitrate") in engine.AUDIO_BITRATES:
            self.ab_var.set(s["audio_bitrate"])
        self.pl_var.set(bool(s.get("playlist", False)))
        self.sub_var.set(bool(s.get("subtitles", False)))
        if s.get("cookies") in engine.COOKIE_BROWSERS:
            self.ck_var.set(s["cookies"])
        self._mode_changed()

    def _collect_options(self, use_versions: bool = False) -> Options:
        o = self._collect_base()
        if use_versions and self.versions and o.mode == "video":
            v = self.versions.get(self.q_var.get())
            if v:
                o.format_id = engine.format_selector(v)
                o.merge = v.get("merge")
                o.height = v.get("height")
                o.family = v.get("family")
        return o

    def _collect_base(self) -> Options:
        return Options(
            out_dir=self.dir_var.get().strip() or default_download_dir(),
            mode="audio" if self.mode_var.get() == "Audio" else "video",
            quality=self.std_q if self.versions is not None else self.q_var.get(),
            codec=self.c_var.get(),
            audio_format=self.af_var.get(),
            audio_bitrate=self.ab_var.get(),
            playlist=bool(self.pl_var.get()),
            subtitles=bool(self.sub_var.get()),
            cookies=self.ck_var.get(),
        )

    def _persist(self):
        o = self._collect_options()
        save_settings({
            "out_dir": o.out_dir, "mode": self.mode_var.get(), "quality": o.quality, "codec": o.codec,
            "audio_format": o.audio_format, "audio_bitrate": o.audio_bitrate, "playlist": o.playlist,
            "subtitles": o.subtitles, "cookies": o.cookies,
        })

    def _busy_rows(self) -> list:
        return [r for r in self.rows.values() if r.status in BUSY and not r.job.cancel.is_set()]

    def _on_close(self):
        if self._closing:
            return
        dlg = getattr(self, "_quit_dialog", None)
        if dlg is not None and dlg.winfo_exists():
            dlg.lift()
            return
        busy = self._busy_rows()
        if busy:
            running = sum(1 for r in busy if r.status != "queued")
            waiting = len(busy) - running
            parts = []
            if running:
                parts.append(f"{running} download{'s are' if running > 1 else ' is'} still running")
            if waiting:
                parts.append(f"{waiting} {'are' if waiting > 1 else 'is'} waiting" if running else
                             f"{waiting} download{'s are' if waiting > 1 else ' is'} waiting")
            body = " and ".join(parts) + ". If you quit now, they stop and their unfinished files are removed."
            self._quit_dialog = ConfirmDialog(self, "Quit while downloading?", body, "Keep downloading",
                                              "Quit anyway", on_confirm=self._quit_now)
            return
        self._quit_now()

    def _quit_now(self):
        self._closing = True
        for r in self.rows.values():
            r.job.cancel.set()
        job = self.active
        if job is not None:
            job.stop()  # stops ffmpeg too
            removed = job.cleanup()
            LOG.info("quit during job: stopped, removed %d unfinished file(s)", len(removed))
        self._kill_probes()
        self._persist()
        self.destroy()
        os._exit(0)  # the worker thread is stopped; don't wait for it

    # ------------------------------------------------------------ events --- #
    def _mode_changed(self):
        if self.mode_var.get() == "Audio":
            self.video_opts.pack_forget()
            self.audio_opts.pack(anchor="w")
            self.sub_cb.configure(state="disabled")
        else:
            self.audio_opts.pack_forget()
            self.video_opts.pack(anchor="w")
            self.sub_cb.configure(state="normal")

    def _url_text(self) -> str:
        return self.url_entry.get()

    def _set_url_text(self, text: str) -> None:
        self.url_entry.delete(0, "end")
        if text:
            self.url_entry.insert(0, text)

    def _on_focus(self, event):
        # Auto-fill the box if a YouTube link is waiting on the clipboard.
        if event.widget is not self or self._url_text().strip():
            return
        try:
            clip = self.clipboard_get()
        except Exception:
            return
        url = engine.extract_url(clip)
        if url and engine.is_youtube(url) and url != self._last_clip:
            self._last_clip = url
            self._set_url_text(url)

    def _paste(self):
        try:
            clip = self.clipboard_get()
        except Exception:
            clip = ""
        url = engine.extract_url(clip) or clip.strip()
        if url:
            self._last_clip = url
            self._set_url_text(url)
            self._schedule_fetch_now()
        else:
            self._set_state("Clipboard is empty.", MUTED)

    def _clear_url(self):
        self._set_url_text("")
        self.url_entry.focus_set()

    def _browse(self):
        d = filedialog.askdirectory(initialdir=self.dir_var.get() or default_download_dir(), title="Save downloads to")
        if d:
            self.dir_var.set(os.path.normpath(d))
            self._persist()

    def _open_dir(self):
        d = self.dir_var.get().strip() or default_download_dir()
        try:
            os.makedirs(d, exist_ok=True)
        except OSError as e:
            self._set_state(f"Can't open that folder: {e.strerror or e}. Choose another with Browse…", RED)
            return
        reveal(d)

    def _set_state(self, text, color=ACCENT):
        self.p_state.configure(text=text, text_color=color)

    # ----------------------------------------------------------- preview --- #
    def _schedule_fetch(self):
        if self._debounce:
            self.after_cancel(self._debounce)
        self._debounce = self.after(550, self._start_fetch)

    def _schedule_fetch_now(self):
        if self._debounce:
            self.after_cancel(self._debounce)
        self._debounce = self.after(10, self._start_fetch)

    def _apply_versions(self, choices):
        if self.versions is None:
            self.std_q = self.q_var.get() if self.q_var.get() in engine.QUALITIES else self.std_q
        self.versions = {v["label"]: v for v in choices}
        labels = list(self.versions)
        self.q_menu.configure(values=labels, width=440)
        self.q_var.set(labels[0])
        self.q_lbl.configure(text="Version")
        self.c_lbl.pack_forget()
        self.c_menu.pack_forget()

    def _restore_menu(self):
        if self.versions is None:
            return
        self.versions = None
        self.q_menu.configure(values=list(engine.QUALITIES), width=130)
        self.q_var.set(self.std_q if self.std_q in engine.QUALITIES else "1080p")
        self.q_lbl.configure(text="Quality")
        self.c_lbl.pack(side="left", padx=(0, 6))
        self.c_menu.pack(side="left")

    def _reset_preview(self, msg="Paste a link to see the video here"):
        self.retry_btn.grid_remove()
        self._restore_menu()
        self.p_avail.configure(text="")
        self.last_report = None
        self.info = None
        self.info_url = None
        self.p_title.configure(text=msg)
        self.p_meta.configure(text="")
        self._set_state("")
        try:
            self.thumb.configure(image=self._blank_img, text="No preview")
        except Exception:  # noqa: BLE001 - the preview box must never block a lookup
            LOG.error("thumbnail reset failed:\n%s", traceback.format_exc())
        if self._thumb_ref is not None:
            self._old_thumbs = (self._old_thumbs + [self._thumb_ref])[-3:]  # keep alive a little longer
        self._thumb_ref = None

    def _start_fetch(self):
        self._debounce = None
        self._kill_probes()
        url = engine.extract_url(self._url_text())
        if not url:
            self.fetch_token += 1
            if not self._url_text().strip():
                self._reset_preview()
            return
        self.fetch_token += 1
        token = self.fetch_token
        try:
            self._reset_preview("Looking up video…")
            self._set_state("Fetching details…", ACCENT)
        except Exception:  # noqa: BLE001 - always start the lookup, even if the preview misbehaves
            LOG.error("preview reset failed:\n%s", traceback.format_exc())
        playlist, cookies = bool(self.pl_var.get()), self.ck_var.get()

        def work():
            t0 = time.time()
            LOG.info("lookup #%d start: %s", token, url)
            try:
                info = self._probe(token, url, playlist, cookies)
                for w in info.get("warnings") or []:
                    LOG.warning("lookup #%d yt-dlp: %s", token, w)
                LOG.info("lookup #%d ok in %.1fs: %s (max %sp)", token, time.time() - t0, info.get("title"),
                         (info.get("analysis") or {}).get("max_height"))
                img = None
                if info.get("thumbnail"):
                    try:
                        img = engine.prepare_thumbnail(engine.fetch_thumbnail(info["thumbnail"]))
                    except Exception as e:  # noqa: BLE001 - the preview is optional
                        LOG.info("lookup #%d: no preview picture (%s)", token, e)
                        img = None
                self.events.put(("info", token, url, info, img))
            except _Superseded:
                LOG.info("lookup #%d superseded by a newer one", token)
            except Exception as e:  # noqa: BLE001
                msg = e.args[0] if isinstance(e, _LookupFailed) else engine.friendly_error(e)
                LOG.error("lookup #%d failed after %.1fs: %s", token, time.time() - t0, msg)
                self.events.put(("info_err", token, url, msg))

        threading.Thread(target=work, daemon=True).start()

    def _probe(self, token, url, playlist, cookies) -> dict:
        """Run the lookup in its own process so it can never be blocked by a running download, and can be killed."""
        fd, out = tempfile.mkstemp(prefix="ytdl_probe_", suffix=".json")
        os.close(fd)
        cmd = engine.child_cmd() + ["--probe", url, "1" if playlist else "0", cookies or "None", out]
        try:
            # Start and register under one lock, so a newer lookup (or quitting) can't miss this one.
            with self._probe_lock:
                if token != self.fetch_token or self._closing:
                    raise _Superseded()
                proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                        stderr=subprocess.DEVNULL, cwd=APP_DIR, creationflags=engine.NO_WINDOW)
                self._probes[token] = proc
            try:
                proc.wait(timeout=LOOKUP_TIMEOUT)
            except subprocess.TimeoutExpired:
                proc.kill()
                raise _LookupFailed(f"Lookup timed out after {LOOKUP_TIMEOUT} s — YouTube didn't answer. "
                                    "Press “Retry lookup”, or click Download anyway (uses the Quality menu).")
            finally:
                self._probes.pop(token, None)
            if token != self.fetch_token:
                raise _Superseded()
            try:
                with open(out, "r", encoding="utf-8") as f:
                    data = json.load(f)
            except Exception:
                raise _LookupFailed(f"Lookup stopped unexpectedly (exit code {proc.returncode}). Press “Retry lookup”.")
        finally:
            try:
                os.remove(out)
            except OSError:
                pass
        if not data.get("ok"):
            for w in data.get("log") or []:
                LOG.warning("lookup #%d yt-dlp: %s", token, w)
            raise _LookupFailed(data.get("error") or "Lookup failed.")
        return data["info"]

    def _kill_probes(self):
        with self._probe_lock:
            procs = list(self._probes.values())
        for proc in procs:
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass

    def _tk_error(self, exc, val, tb):
        LOG.error("UI error:\n%s", "".join(traceback.format_exception(exc, val, tb)))

    def _show_info(self, url, info, img):
        self.info, self.info_url = info, url
        self.p_title.configure(text=info["title"])
        bits = []
        if info.get("uploader"):
            bits.append(info["uploader"])
        if info.get("is_playlist"):
            bits.append(f"playlist · {info['count']} videos")
        elif info.get("duration"):
            bits.append(engine.fmt_duration(info["duration"]))
        self.p_meta.configure(text="  ·  ".join(bits))
        self.last_report = info
        an = info.get("analysis")
        if an and an["versions"]:
            self._apply_versions(engine.build_version_choices(an))
            fam = "  ·  ".join(f"{f} up to {h}p" for f, h in an["families"])
            avail = f"Available: up to {an['max_height']}p  —  {fam}"
            if an.get("audio_kbps"):
                avail += f"  —  audio ~{an['audio_kbps']} kbps"
            self.p_avail.configure(text=avail, text_color=MUTED)
        if info.get("problem"):
            self._set_state("⚠ " + info["problem"], AMBER)
        else:
            self._set_state("Ready to download — pick a version below", GREEN)
        if img is not None:
            try:
                self._thumb_ref = ctk.CTkImage(light_image=img, dark_image=img, size=(192, 108))
                self.thumb.configure(image=self._thumb_ref, text="")
            except Exception:  # noqa: BLE001
                LOG.error("preview picture failed:\n%s", traceback.format_exc())

    def _open_details(self):
        win = ctk.CTkToplevel(self, fg_color=BG)
        win.title("Versions & engine check")
        brand_window(win)
        win.geometry("900x620")
        tb = ctk.CTkTextbox(win, font=ctk.CTkFont(family="Consolas", size=12), fg_color=CARD, text_color=TEXT,
                            border_width=1, border_color=BORDER, wrap="none")
        tb.pack(fill="both", expand=True, padx=16, pady=16)
        tb.insert("1.0", "ENGINE CHECK\n\n  Checking yt-dlp, the JavaScript runtime and ffmpeg…")
        tb.configure(state="disabled")
        report = self.last_report

        def work():
            try:
                checks = engine.diagnose(APP_VERSION)
            except Exception as e:  # noqa: BLE001
                checks = [(False, f"The engine check itself failed: {e}")]
            self.events.put(("diag", win, tb, checks, report))

        threading.Thread(target=work, daemon=True).start()
        win.after(150, win.lift)
        win.after(150, win.focus_force)

    def _fill_details(self, win, tb, checks, rep_):
        if not win.winfo_exists():
            return
        lines = ["ENGINE CHECK", ""]
        for ok, text in checks:
            lines.append(("  ✔  " if ok else "  ✘  ") + text)
        if rep_:
            lines += ["", f"VIDEO: {rep_['title']}", ""]
            if rep_.get("problem"):
                lines += ["  ⚠  " + rep_["problem"], ""]
            if rep_.get("warnings"):
                lines.append("  Messages from yt-dlp:")
                lines += ["    - " + w[:400] for w in rep_["warnings"]]
                lines.append("")
            if rep_.get("table"):
                lines += ["ALL STREAMS YOUTUBE OFFERED", ""] + ["  " + r for r in rep_["table"].splitlines()]
        else:
            lines += ["", "Paste a video link to see every stream YouTube offers for it."]
        tb.configure(state="normal")
        tb.delete("1.0", "end")
        tb.insert("1.0", "\n".join(lines))
        tb.configure(state="disabled")

    # ----------------------------------------------------------- queueing --- #
    def _download(self):
        url = engine.extract_url(self._url_text())
        if not url:
            self._set_state("Paste a valid link first.", RED)
            self.url_entry.focus_set()
            return
        known = bool(self.info and self.info_url == url)
        opts = self._collect_options(use_versions=known)
        self._persist()
        title = self.info["title"] if known else ""
        self._enqueue(Job(self.next_id, url, opts, title=title, cancel=threading.Event()))
        self.fetch_token += 1  # a lookup still running must not refill the cleared preview
        self._kill_probes()
        self._set_url_text("")
        self._last_text = ""
        self._reset_preview()
        self._set_state("Added to the queue ✓", GREEN)

    def _enqueue(self, job: Job):
        self.next_id = max(self.next_id, job.id) + 1
        self.empty.grid_remove()
        row = Row(self.list, job, self._cancel_row, self._retry_row)
        row.grid(row=self._next_grid_row(), column=0, sticky="ew", padx=6, pady=(0, 8))
        self.rows[job.id] = row
        self.jobq.put(job)

    def _next_grid_row(self) -> int:
        # newest on top: use a decreasing row index
        self._grid_counter = getattr(self, "_grid_counter", 1000) - 1
        return self._grid_counter

    def _cancel_row(self, row: Row):
        row.job.cancel.set()
        if row.status == "queued":
            row.update_state(status="cancelled", detail="Cancelled")
            return
        job = self.active
        if job is not None and job.job is row.job:
            row.update_state(detail="Stopping…")
            threading.Thread(target=job.stop, daemon=True).start()

    def _retry_row(self, row: Row):
        old = row.job
        row.destroy()
        self.rows.pop(old.id, None)
        self._enqueue(Job(self.next_id, old.url, old.opts, title=old.title, cancel=threading.Event()))

    def _clear_finished(self):
        for jid in [i for i, r in self.rows.items() if r.status in ("done", "error", "cancelled")]:
            self.rows.pop(jid).destroy()
        if not self.rows:
            self.empty.grid()

    # ------------------------------------------------------------ worker --- #
    def _worker(self):
        while True:
            job: Job = self.jobq.get()
            if job.cancel.is_set():
                self.events.put(("job", job.id, {"status": "cancelled", "detail": "Cancelled"}))
                continue
            LOG.info("job #%d start: %s (%s, format=%s)", job.id, job.url, job.opts.mode,
                     job.opts.format_id or job.opts.quality)

            def emit(_id=job.id, **k):
                for m in dict.fromkeys(k.pop("problems", None) or []):
                    LOG.warning("job #%d yt-dlp: %s", _id, m[:400])
                if k.get("status") in ("done", "error", "cancelled"):
                    LOG.info("job #%d %s: %s", _id, k["status"], k.get("detail"))
                self.events.put(("job", _id, k))

            proc = engine.JobProcess(job)
            self.active = proc
            try:
                proc.run(emit)
            finally:
                self.active = None
                if proc.cleaned:
                    LOG.info("job #%d: removed unfinished files", job.id)

    def _poll(self):
        try:
            self._poll_once()
        except Exception:  # noqa: BLE001 - never let one bad event freeze the whole window
            LOG.error("poll error:\n%s", traceback.format_exc())
        finally:
            self.after(100, self._poll)

    def _poll_once(self):
        cur = self._url_text()
        if cur != self._last_text:
            self._last_text = cur
            self._schedule_fetch()
        for _ in range(500):
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            try:
                kind = ev[0]
                if kind == "job":
                    _, jid, fields = ev
                    row = self.rows.get(jid)
                    if row is not None and row.winfo_exists():
                        row.update_state(**fields)
                elif kind == "info":
                    _, token, url, info, img = ev
                    if token == self.fetch_token:
                        self._show_info(url, info, img)
                elif kind == "info_err":
                    _, token, url, msg = ev
                    if token == self.fetch_token:
                        self._reset_preview("Couldn't read that link")
                        self._set_state(msg, RED)
                        self.retry_btn.grid()
                elif kind == "diag":
                    _, win, tb, checks, report = ev
                    self._fill_details(win, tb, checks, report)
                elif kind == "update":
                    _, ok, msg = ev
                    self.upd_btn.configure(state="normal", text="Update downloader engine")
                    self.foot_lbl.configure(text=msg, text_color=GREEN if ok else RED)
            except Exception:  # noqa: BLE001
                LOG.error("event %r failed:\n%s", ev[0], traceback.format_exc())

    # ------------------------------------------------------------ update --- #
    def _update_engine(self):
        if self.active is not None or self._busy_rows():
            self.foot_lbl.configure(text="Wait until the downloads finish, then update the engine.", text_color=AMBER)
            return
        self.upd_btn.configure(state="disabled", text="Updating…")
        self.foot_lbl.configure(text="Updating yt-dlp…", text_color=MUTED)

        def work():
            try:
                r = subprocess.run(
                    [sys.executable, "-m", "pip", "install", "-U", "-q", "yt-dlp[default]", "deno"],
                    capture_output=True, text=True, timeout=300,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if r.returncode == 0:
                    self.events.put(("update", True, "Engine updated — new lookups and downloads use it straight away."))
                else:
                    self.events.put(("update", False, "Update failed: " + (r.stderr.strip().splitlines() or ["unknown"])[-1][:120]))
            except Exception as e:  # noqa: BLE001
                self.events.put(("update", False, f"Update failed: {e}"))

        threading.Thread(target=work, daemon=True).start()


def show_crash(log_path: str) -> None:
    """The app's own crash notice (no Windows message box)."""
    try:
        w = ctk.CTk(fg_color=CARD)
        w.title("YT Downloader")
        w.resizable(False, False)
        box = ctk.CTkFrame(w, fg_color="transparent")
        box.pack(padx=24, pady=(20, 18))
        ctk.CTkLabel(box, text="YT Downloader had to close", font=font(16, "bold"), text_color=TEXT,
                     anchor="w").pack(fill="x")
        ctk.CTkLabel(box, text=f"Something went wrong. The details were saved to:\n{log_path}\n\n"
                               "Send that file along if you report the problem.", font=font(13), text_color=TEXT,
                     anchor="w", justify="left", wraplength=420).pack(fill="x", pady=(8, 20))
        ctk.CTkButton(box, text="Close", width=110, height=34, corner_radius=10, font=font(13, "bold"),
                      fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color="white",
                      command=w.destroy).pack(anchor="e")
        w.bind("<Return>", lambda e: w.destroy())
        w.bind("<Escape>", lambda e: w.destroy())
        w.mainloop()
    except Exception:  # noqa: BLE001
        pass


def main():
    try:
        App().mainloop()
    except Exception:
        log = os.path.join(DATA_DIR, "crash.log")
        try:
            with open(log, "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n" + traceback.format_exc() + "\n")
        except OSError:
            log = os.path.join(tempfile.gettempdir(), "YT Downloader.log")
        LOG.error("crash:\n%s", traceback.format_exc())
        show_crash(log)
        raise


if __name__ == "__main__":
    main()
