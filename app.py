"""YT Downloader — paste a link, pick a quality, download. Powered by yt-dlp."""
from __future__ import annotations

APP_VERSION = "1.6.0"  # the one place the version is written
GITHUB_REPO = "alistotleLB/YT-Downloader"
GITHUB_URL = f"https://github.com/{GITHUB_REPO}"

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
import tkinter as tk
import webbrowser

import customtkinter as ctk
import yt_dlp
from PIL import Image

import appinfo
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

# Download engine (yt-dlp) status: one colour, one meaning, always with words.
#   green = fine, amber = needs you, red = failed, blue = working, grey = unknown
ENGINE_STATES = {
    "checking": (MUTED, "Checking for engine updates…"),
    "current": (GREEN, "Engine up to date"),
    "available": (AMBER, "Engine update available"),
    "updating": (ACCENT, "Updating engine…"),
    "updated": (GREEN, "Engine updated"),
    "failed": (RED, "Engine update failed"),
    "offline": (MUTED, "Couldn't check for engine updates"),
}

# First-run tour: (widget attribute on App, one plain sentence)
TOUR = [
    ("url_entry", "Paste a YouTube link here. The app looks the video up straight away."),
    ("q_menu", "Pick the version you want. Once a link is in, this list shows the qualities that video really offers."),
    ("dl_btn", "Press Download. You can add more links while it works; they wait their turn."),
    ("qwrap", "Your downloads show up here. Cancel stops one at once, and Show file opens its folder."),
]


def font(size=13, weight="normal"):
    return ctk.CTkFont(family=FONT, size=size, weight=weight)


APP_DIR = engine.app_dir()
# Test-only switch (ignored in the built .exe): keep settings and log in a test folder, not the real ones.
_TEST_DATA = os.environ.get("YTDL_TEST_DATA_DIR") if not getattr(sys, "frozen", False) else None
# Installed copies (Program files can't hold per-user files safely) keep settings and log in AppData;
# the portable zip keeps them next to the exe.
INSTALLED = getattr(sys, "frozen", False) and appinfo.is_installed(APP_DIR)


def _data_dir() -> str:
    if _TEST_DATA:
        return _TEST_DATA
    if INSTALLED:
        d = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "YT Downloader")
        try:
            os.makedirs(d, exist_ok=True)
            return d
        except OSError:
            pass
    return APP_DIR


DATA_DIR = _data_dir()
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


def _px_font(widget, size: int, weight: str = "normal") -> tuple:
    """A plain Tk font tuple at the same scaled size customtkinter would use (for text-widget tags)."""
    scale = ctk.ScalingTracker.get_widget_scaling(widget)
    return (FONT, -round(size * scale), weight)


class AboutWindow(ctk.CTkToplevel):
    """About, engine status and What's new in one window. Left: who and what; right: engine, then changes.
    Opened from the footer, or by itself (whats_new=True) the first time a new version starts."""

    def __init__(self, app: "App", whats_new: bool = False):
        super().__init__(app, fg_color=BG)
        self.app = app
        self.title(f"What's new in YT Downloader {APP_VERSION}" if whats_new else "About YT Downloader")
        brand_window(self)
        self.resizable(False, False)
        self.transient(app)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # Left: identity
        left = ctk.CTkFrame(self, fg_color=CARD, corner_radius=14, border_width=1, border_color=BORDER,
                            width=200, height=548)
        left.grid(row=0, column=0, rowspan=2, sticky="ns", padx=(16, 8), pady=16)
        left.pack_propagate(False)
        try:
            ico = Image.open(ICON_PATH)
            ico.size = (256, 256)  # pick the largest picture inside the .ico
            self._icon = ctk.CTkImage(light_image=ico.convert("RGBA"), dark_image=ico.convert("RGBA"), size=(72, 72))
            ctk.CTkLabel(left, text="", image=self._icon).pack(anchor="w", padx=18, pady=(22, 14))
        except Exception:  # noqa: BLE001 - icon missing: no picture
            pass
        ctk.CTkLabel(left, text="YT Downloader", font=font(20, "bold"), text_color=TEXT, anchor="w").pack(
            fill="x", padx=18)
        ctk.CTkLabel(left, text=f"Version {APP_VERSION}", font=font(13), text_color=MUTED, anchor="w").pack(
            fill="x", padx=18)
        self.app_upd_lbl = ctk.CTkLabel(left, text="", font=font(12), text_color=MUTED, anchor="w",
                                        justify="left", wraplength=164)
        self.app_upd_lbl.pack(fill="x", padx=18, pady=(2, 0))
        self.app_upd_btn = ctk.CTkButton(left, text="", width=164, height=32, corner_radius=10,
                                         font=font(13, "bold"), fg_color=ACCENT, hover_color=ACCENT_HOVER,
                                         text_color="white")
        link = dict(height=26, corner_radius=6, font=ctk.CTkFont(family=FONT, size=13, underline=True),
                    fg_color="transparent", hover_color=CARD2, text_color=ACCENT, anchor="w")
        self.app_notes_btn = ctk.CTkButton(left, text="See what's new", command=app.show_update_notes, **link)
        self._app_gap = ctk.CTkFrame(left, fg_color="transparent", width=1, height=14)
        self._app_gap.pack(padx=18)
        if GITHUB_URL:
            ctk.CTkButton(left, text="GitHub page", command=lambda: webbrowser.open(GITHUB_URL), **link).pack(
                fill="x", padx=12)
        ctk.CTkButton(left, text="Take the tour again", command=self._tour, **link).pack(fill="x", padx=12)
        ctk.CTkLabel(left, text="Created by Ali Chehade Farhat", font=font(12), text_color=MUTED, anchor="w",
                     justify="left", wraplength=164).pack(side="bottom", fill="x", padx=18, pady=(0, 18))

        right = ctk.CTkFrame(self, fg_color="transparent")
        right.grid(row=0, column=1, sticky="nsew", padx=(8, 16), pady=(16, 0))
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=1)

        # Right, top: the download engine
        eng = ctk.CTkFrame(right, fg_color=CARD, corner_radius=14, border_width=1, border_color=BORDER)
        eng.grid(row=0, column=0, sticky="ew")
        eng.grid_columnconfigure(1, weight=1)
        ctk.CTkLabel(eng, text="Engine", font=font(15, "bold"), text_color=TEXT, anchor="w").grid(
            row=0, column=0, columnspan=3, sticky="w", padx=18, pady=(14, 2))
        ctk.CTkLabel(eng, text="yt-dlp", font=font(13), text_color=MUTED, anchor="w").grid(
            row=1, column=0, sticky="w", padx=(18, 24))
        st = ctk.CTkFrame(eng, fg_color="transparent")
        st.grid(row=1, column=1, columnspan=2, sticky="w")
        self.dot = ctk.CTkFrame(st, width=10, height=10, corner_radius=5, fg_color=MUTED)
        self.dot.pack(side="left", padx=(0, 8))
        self.state_lbl = ctk.CTkLabel(st, text="", font=font(13), text_color=TEXT, anchor="w")
        self.state_lbl.pack(side="left")
        ctk.CTkLabel(eng, text="Installed", font=font(13), text_color=MUTED, anchor="w").grid(
            row=2, column=0, sticky="w", padx=(18, 24), pady=(8, 0))
        self.inst_lbl = ctk.CTkLabel(eng, text="", font=font(13), text_color=TEXT, anchor="w")
        self.inst_lbl.grid(row=2, column=1, sticky="w", pady=(8, 0))
        ctk.CTkLabel(eng, text="Latest", font=font(13), text_color=MUTED, anchor="w").grid(
            row=3, column=0, sticky="w", padx=(18, 24))
        self.latest_lbl = ctk.CTkLabel(eng, text="", font=font(13), text_color=TEXT, anchor="w")
        self.latest_lbl.grid(row=3, column=1, sticky="w")
        holder = ctk.CTkFrame(eng, fg_color="transparent", height=6)  # keeps its height when the bar hides
        holder.grid(row=4, column=0, columnspan=3, sticky="ew", padx=18, pady=(10, 0))
        holder.pack_propagate(False)
        self.bar = ctk.CTkProgressBar(holder, height=4, corner_radius=2, fg_color=BORDER, progress_color=ACCENT,
                                      mode="indeterminate")
        self.detail = ctk.CTkLabel(eng, text="", font=font(12), text_color=MUTED, anchor="w", justify="left",
                                   wraplength=440)
        self.detail.grid(row=5, column=0, columnspan=3, sticky="ew", padx=18, pady=(6, 0))
        btns = ctk.CTkFrame(eng, fg_color="transparent")
        btns.grid(row=6, column=0, columnspan=3, sticky="e", padx=16, pady=(8, 14))
        self.check_btn = ctk.CTkButton(btns, text="Check for updates", width=150, height=34, corner_radius=10,
                                       font=font(13), fg_color=CARD2, hover_color=BORDER, text_color=TEXT,
                                       command=app.check_engine)
        self.check_btn.pack(side="left", padx=(0, 8))
        self.update_btn = ctk.CTkButton(btns, text="Update engine", width=140, height=34, corner_radius=10,
                                        font=font(13, "bold"), command=app._update_engine)
        self.update_btn.pack(side="left")

        # Right, below: What's new (this version first, then earlier ones)
        wn = ctk.CTkFrame(right, fg_color=CARD, corner_radius=14, border_width=1, border_color=BORDER)
        wn.grid(row=1, column=0, sticky="nsew", pady=(12, 0))
        wn.grid_columnconfigure(0, weight=1)
        wn.grid_rowconfigure(1, weight=1)
        ctk.CTkLabel(wn, text=f"What's new in {APP_VERSION}", font=font(15, "bold"), text_color=TEXT,
                     anchor="w").grid(row=0, column=0, sticky="w", padx=18, pady=(14, 0))
        self.notes = ctk.CTkTextbox(wn, fg_color=CARD, text_color=TEXT, font=font(13), wrap="word",
                                    border_width=0, activate_scrollbars=True)
        self.notes.grid(row=1, column=0, sticky="nsew", padx=(10, 6), pady=(2, 10))
        self._fill_notes()

        self.close_btn = ctk.CTkButton(self, text="Got it" if whats_new else "Close", width=110, height=34,
                                       corner_radius=10, font=font(13, "bold"), fg_color=ACCENT,
                                       hover_color=ACCENT_HOVER, text_color="white", command=self.destroy)
        self.close_btn.grid(row=1, column=1, sticky="e", padx=16, pady=(12, 16))
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Return>", lambda e: self.destroy())

        self.refresh()
        self.update_idletasks()
        w, h = 720, 580
        x = app.winfo_rootx() + (app.winfo_width() - w) // 2
        y = app.winfo_rooty() + (app.winfo_height() - h) // 3
        self.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")
        self.after(150, self.lift)

    def _fill_notes(self):
        tb = self.notes._textbox
        tb.tag_configure("b", font=_px_font(self, 13, "bold"))
        tb.tag_configure("h", font=_px_font(self, 13, "bold"), foreground=MUTED, spacing1=6)
        tb.tag_configure("gap", font=_px_font(self, 6))
        sections = appinfo.changelog_sections(appinfo.read_changelog(APP_DIR))
        current = [s for s in sections if s[0] == APP_VERSION]
        older = [s for s in sections if s[0] != APP_VERSION]
        if not current:
            self.notes.insert("end", "General performance and stability improvements.\n")
        for _v, _d, items in current:
            for name, text in items:
                if name:
                    self.notes.insert("end", name + ": ", "b")
                self.notes.insert("end", text + "\n")
                self.notes.insert("end", "\n", "gap")
        if older:
            self.notes.insert("end", "\nEarlier versions\n", "h")
        for v, d, items in older:
            self.notes.insert("end", f"{v}" + (f"  ·  {d}" if d else "") + "\n", "b")
            for name, text in items:
                self.notes.insert("end", (f"{name}: " if name else "") + text + "\n")
            self.notes.insert("end", "\n", "gap")
        self.notes.configure(state="disabled")

    def _tour(self):
        self.destroy()
        self.app.start_tour()

    def refresh(self):
        """Show the app's current engine and app-update status (called whenever either changes)."""
        a = self.app
        upd, dl = a.app_update, a.app_dl
        text, color, button, notes = "", MUTED, None, False  # button: (words, command)
        if INSTALLED and dl[0] == "downloading":
            pct = f" {round(dl[2] * 100)}%" if dl[2] is not None else ""
            text, color, notes = f"Downloading version {dl[1]}…{pct}", AMBER, True
        elif INSTALLED and dl[0] == "ready":
            text, color, notes = f"Version {dl[1]} is ready to install.", AMBER, True
            button = ("Restart to update", a.restart_to_update)
        elif upd[0] == "available":
            page = upd[2]
            if INSTALLED and dl[0] == "failed" and a.app_release.get("setup_url"):
                text, color = f"Couldn't download version {upd[1]}. Check your internet connection.", RED
                button = ("Try again", a._download_update)
            elif INSTALLED and a.app_release.get("setup_url"):
                text, color = f"Version {upd[1]} is out.", AMBER
            elif INSTALLED:
                text, color = f"Version {upd[1]} is out.", AMBER
                button = (f"Get {upd[1]}", lambda: webbrowser.open(page))
            else:
                text, color = f"Version {upd[1]} is out. This portable copy doesn't update itself.", AMBER
                button = (f"Get {upd[1]}", lambda: webbrowser.open(page))
            notes = True
        else:
            text = {"current": "This is the newest version.",
                    "offline": "Couldn't check for a newer version.",
                    "checking": "Checking for a newer version…"}.get(upd[0], "")
        self.app_upd_lbl.configure(text=text, text_color=color)
        if button:
            self.app_upd_btn.configure(text=button[0], command=button[1])
            self.app_upd_btn.pack(fill="x", padx=18, pady=(6, 0), before=self._app_gap)
        else:
            self.app_upd_btn.pack_forget()
        if notes:
            self.app_notes_btn.pack(fill="x", padx=12, pady=(2, 0), before=self._app_gap)
        else:
            self.app_notes_btn.pack_forget()
        color, words = ENGINE_STATES[a.engine_state]
        self.dot.configure(fg_color=color)
        self.state_lbl.configure(text=words, text_color=color if a.engine_state != "checking" else TEXT)
        self.inst_lbl.configure(text=a.engine_installed)
        self.latest_lbl.configure(text=a.engine_latest or "—")
        msg, msg_color = a.engine_detail()
        self.detail.configure(text=msg, text_color=msg_color)
        working = a.engine_state in ("checking", "updating")
        if working:
            self.bar.pack(fill="x", expand=True)
            self.bar.start()
        else:
            self.bar.stop()
            self.bar.pack_forget()
        self.check_btn.configure(state="disabled" if working else "normal")
        needs = a.engine_state in ("available", "failed")
        if getattr(sys, "frozen", False):
            self.update_btn.configure(state="disabled", fg_color=CARD2, text_color_disabled=MUTED)
        else:
            self.update_btn.configure(state="disabled" if working else "normal",
                                      fg_color=ACCENT if needs else CARD2,
                                      hover_color=ACCENT_HOVER if needs else BORDER,
                                      text_color="white" if needs else TEXT, text_color_disabled=MUTED)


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

        self._had_settings = os.path.exists(SETTINGS_PATH)  # no file yet = fresh install (tour, not What's new)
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

        self.engine_state = "checking"  # see ENGINE_STATES
        self.engine_installed = yt_dlp.version.__version__
        self.engine_latest = None
        self.engine_msg = None  # (text, colour) that overrides the usual detail line, e.g. why an update failed
        self.app_update = ("checking",)  # or ("current",), ("offline",), ("available", version, page link)
        self.app_release = {}  # newest release: "setup_url" (installer link or None), "notes" [(name, text)]
        self.app_dl = ("idle",)  # installed copies: ("downloading", v, fraction|None), ("ready", v, path),
        # ("failed", v, why)
        self.about = None
        self._tour_step = None

        self._build()
        self._load_settings_into_ui()
        self._render_engine()
        if _TEST_DATA:  # tests set the engine status themselves and never go online
            self.engine_state = "offline"
            self.app_update = ("offline",)
            self._render_engine()
        else:
            self.check_engine()
        self._first_run()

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
        prev.bind("<Configure>", self._fit_preview_text)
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
        qwrap = self.qwrap = self._card(self)
        qwrap.grid(row=4, column=0, sticky="nsew", padx=24, pady=(0, 6))
        qwrap.grid_columnconfigure(0, weight=1)
        qwrap.grid_rowconfigure(2, weight=1)
        qh = ctk.CTkFrame(qwrap, fg_color="transparent")
        qh.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 0))
        qh.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(qh, text="Downloads", font=font(15, "bold"), text_color=TEXT, anchor="w").grid(
            row=0, column=0, sticky="w")
        ctk.CTkButton(qh, text="Clear finished", width=110, height=26, font=font(12), corner_radius=8,
                      fg_color="transparent", hover_color=BORDER, text_color=MUTED,
                      command=self._clear_finished).grid(row=0, column=1)
        self._build_tour_card(qwrap)  # row 1, shown only during the tour
        self.list = ctk.CTkScrollableFrame(qwrap, fg_color="transparent")
        self.list.grid(row=2, column=0, sticky="nsew", padx=8, pady=(4, 8))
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
        # Engine status: a coloured dot plus words; clicking it opens About, where the update buttons are.
        status = ctk.CTkFrame(foot, fg_color="transparent")
        status.grid(row=0, column=1, padx=(8, 4))
        self.eng_dot = ctk.CTkFrame(status, width=10, height=10, corner_radius=5, fg_color=MUTED)
        self.eng_dot.pack(side="left", padx=(0, 2))
        self.eng_btn = ctk.CTkButton(status, text="", height=30, font=font(12), corner_radius=8,
                                     fg_color="transparent", hover_color=BORDER, text_color=TEXT,
                                     command=self.open_about)
        self.eng_btn.pack(side="left")
        self.app_upd_foot = ctk.CTkButton(foot, text="", height=30, font=font(12, "bold"), corner_radius=8,
                                          fg_color="transparent", hover_color=BORDER, text_color=AMBER,
                                          command=self.open_about)  # shown only when a new app version is out
        ctk.CTkButton(foot, text="Engine check", width=100, height=30, font=font(12), corner_radius=8,
                      fg_color="transparent", hover_color=BORDER, text_color=MUTED,
                      command=self._open_details).grid(row=0, column=2)
        ctk.CTkButton(foot, text="About", width=76, height=30, font=font(12), corner_radius=8,
                      fg_color=CARD2, hover_color=BORDER, text_color=TEXT, command=self.open_about).grid(
            row=0, column=3, padx=(6, 0))
        if not engine.find_deno() and not shutil.which("node"):
            self.foot_lbl.configure(
                text="⚠ No JavaScript runtime found — YouTube quality will be limited. Click “Engine check”.",
                text_color=AMBER)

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
            **{k: self.settings[k] for k in ("tour_seen", "last_version_seen") if k in self.settings},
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

    def _fit_preview_text(self, event):
        """Wrap the preview's text to the room it really has, so nothing is cut off in a small window.
        Room = card width minus the picture (216 px) and the buttons column (about 144 px)."""
        scale = ctk.ScalingTracker.get_widget_scaling(self)
        wrap = max(240, int(event.width / scale) - 360)
        if wrap != getattr(self, "_preview_wrap", None):
            self._preview_wrap = wrap
            for lbl in (self.p_title, self.p_state, self.p_avail):
                lbl.configure(wraplength=wrap)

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
        self.list.grid()  # hidden during the tour while empty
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
                elif kind == "engine_latest":
                    _, latest, err = ev
                    self._engine_checked(latest, err)
                elif kind == "app_latest":
                    _, version, page, err, setup_url, notes = ev
                    self._app_checked(version, page, err, setup_url, notes)
                elif kind == "app_dl":
                    self._app_dl_event(*ev[1:])
                elif kind == "update":
                    _, ok, why, version = ev
                    self._engine_updated(ok, why, version)
            except Exception:  # noqa: BLE001
                LOG.error("event %r failed:\n%s", ev[0], traceback.format_exc())

    # ------------------------------------------------- first run & tour --- #
    def _first_run(self):
        """Once at start: the tour on a fresh install, What's new the first time a new version opens."""
        screen = appinfo.startup_screen(self.settings, self._had_settings, APP_VERSION)
        last = self.settings.get("last_version_seen")
        changed = False
        if not isinstance(last, str) or appinfo.is_newer(APP_VERSION, last):
            self.settings["last_version_seen"] = APP_VERSION
            changed = True
        if screen == "tour":
            self.settings["tour_seen"] = True  # shown once, even if the app is closed halfway through
            changed = True
            self.after(500, self.start_tour)
        elif screen == "whats_new":
            self.after(800, lambda: self.open_about(whats_new=True))
        if changed:
            self._persist()
        LOG.info("first-run screen: %s", screen or "none")

    def _build_tour_card(self, parent):
        """The tour lives inside the Downloads card: it never covers the app or blocks it."""
        card = self.tour_card = ctk.CTkFrame(parent, fg_color=CARD2, corner_radius=12, border_width=1,
                                             border_color=ACCENT)
        card.grid(row=1, column=0, sticky="ew", padx=14, pady=(10, 2))
        card.grid_columnconfigure(2, weight=1)
        self.tour_num = ctk.CTkLabel(card, text="1", width=56, font=font(40, "bold"), text_color=ACCENT)
        self.tour_num.grid(row=0, column=0, rowspan=2, padx=(16, 8), pady=12)
        ctk.CTkFrame(card, width=1, height=1, fg_color=BORDER).grid(row=0, column=1, rowspan=2, sticky="ns", pady=14)
        self.tour_count = ctk.CTkLabel(card, text="", font=font(12), text_color=MUTED, anchor="w")
        self.tour_count.grid(row=0, column=2, sticky="sw", padx=16, pady=(12, 0))
        self.tour_text = ctk.CTkLabel(card, text="", font=font(14), text_color=TEXT, anchor="w", justify="left",
                                      wraplength=400)
        self.tour_text.grid(row=1, column=2, sticky="nw", padx=16, pady=(0, 12))
        btns = ctk.CTkFrame(card, fg_color="transparent")
        btns.grid(row=0, column=3, rowspan=2, padx=(8, 16))
        plain = dict(width=76, height=34, corner_radius=10, font=font(13), fg_color="transparent",
                     border_width=1, border_color=BORDER, hover_color=BORDER, text_color=TEXT)
        ctk.CTkButton(btns, text="Skip", command=self.end_tour, **plain).pack(side="left", padx=(0, 8))
        self.tour_back = ctk.CTkButton(btns, text="Back", command=lambda: self._tour_go(-1), **plain)
        self.tour_back.pack(side="left", padx=(0, 8))
        self.tour_next = ctk.CTkButton(btns, text="Next", width=84, height=34, corner_radius=10,
                                       font=font(13, "bold"), fg_color=ACCENT, hover_color=ACCENT_HOVER,
                                       text_color="white", command=lambda: self._tour_go(1))
        self.tour_next.pack(side="left")
        card.grid_remove()
        # A 2 px ring around the control a step talks about: four thin strips placed around it.
        self._ring = [tk.Frame(self, bg=ACCENT, highlightthickness=0, bd=0) for _ in range(4)]

    def start_tour(self):
        if not self.winfo_exists():
            return
        self._tour_step = 0
        self.tour_card.grid()
        if not self.rows:  # the tour card says what to do first; an empty list would only show a scrollbar
            self.list.grid_remove()
        self.bind("<Escape>", lambda e: self.end_tour())
        self._tour_show()

    def _tour_go(self, step):
        if self._tour_step is None:
            return
        i = self._tour_step + step
        if i >= len(TOUR):
            self.end_tour()
            return
        self._tour_step = max(0, i)
        self._tour_show()

    def _tour_show(self):
        i = self._tour_step
        name, text = TOUR[i]
        self.tour_num.configure(text=str(i + 1))
        self.tour_count.configure(text=f"{i + 1} of {len(TOUR)}")
        self.tour_text.configure(text=text)
        self.tour_back.configure(state="normal" if i else "disabled", border_color=BORDER if i else CARD2)
        self.tour_next.configure(text="Done" if i == len(TOUR) - 1 else "Next")
        target, gap = getattr(self, name), 4
        top, bottom, left, right = self._ring
        top.place(in_=target, x=-gap, y=-gap, relwidth=1, width=2 * gap, height=2)
        bottom.place(in_=target, x=-gap, rely=1, y=gap - 2, relwidth=1, width=2 * gap, height=2)
        left.place(in_=target, x=-gap, y=-gap, relheight=1, height=2 * gap, width=2)
        right.place(in_=target, relx=1, x=gap - 2, y=-gap, relheight=1, height=2 * gap, width=2)
        for r in self._ring:
            r.lift()

    def end_tour(self):
        self._tour_step = None
        for r in self._ring:
            r.place_forget()
        self.tour_card.grid_remove()
        self.list.grid()
        self.unbind("<Escape>")

    # ------------------------------------------------------------ about --- #
    def open_about(self, whats_new: bool = False):
        if self.about is not None and self.about.winfo_exists():
            self.about.lift()
            return
        self.about = AboutWindow(self, whats_new=whats_new)

    # ----------------------------------------------------- engine status --- #
    def engine_detail(self) -> tuple:
        """The one plain sentence under the engine status in About, and its colour."""
        if self.engine_msg:
            return self.engine_msg
        frozen = getattr(sys, "frozen", False)
        st, latest = self.engine_state, self.engine_latest
        if st == "checking":
            return "Looking online for the newest version…", MUTED
        if st == "current":
            return "You have the newest version.", MUTED
        if st == "available":
            if frozen:
                return f"Version {latest} is out. It comes with the next YT Downloader update.", MUTED
            return f"Version {latest} is out. Updating keeps YouTube downloads working.", MUTED
        if st == "updating":
            return "Downloading and installing. This can take a minute.", MUTED
        if st == "updated":
            return f"Now using {self.engine_installed}. New lookups and downloads use it straight away.", MUTED
        if st == "offline":
            return "Check your internet connection, then press Check for updates.", MUTED
        return "", MUTED

    def _set_engine(self, state, msg=None):
        self.engine_state, self.engine_msg = state, msg
        self._render_engine()

    def _render_engine(self):
        color, words = ENGINE_STATES[self.engine_state]
        self.eng_dot.configure(fg_color=color)
        self.eng_btn.configure(text=words)
        if INSTALLED and self.app_dl[0] == "ready":
            self.app_upd_foot.configure(text=f"Version {self.app_dl[1]} is ready — see About")
            self.app_upd_foot.grid(row=1, column=1, columnspan=3, sticky="e")
        elif self.app_update[0] == "available":
            self.app_upd_foot.configure(text=f"New version {self.app_update[1]} — see About")
            self.app_upd_foot.grid(row=1, column=1, columnspan=3, sticky="e")
        else:
            self.app_upd_foot.grid_remove()
        if self.about is not None and self.about.winfo_exists():
            self.about.refresh()

    def check_engine(self):
        """Compare the installed engine with the newest on PyPI (in the background)."""
        if self.engine_state == "updating":
            return
        self._set_engine("checking")
        self.check_app()

        def work():
            try:
                self.events.put(("engine_latest", appinfo.latest_engine_version(), None))
            except Exception as e:  # noqa: BLE001 - offline, PyPI down, odd answer: all "couldn't check"
                self.events.put(("engine_latest", None, str(e)))

        threading.Thread(target=work, daemon=True).start()

    def check_app(self):
        """Is a newer YT Downloader published on GitHub? (in the background)"""
        self.app_update = ("checking",)

        def work():
            try:
                r = appinfo.latest_app_release_info(GITHUB_REPO)
                self.events.put(("app_latest", r["version"], r["page"], None, r["setup_url"], r["notes"]))
            except Exception as e:  # noqa: BLE001 - offline, no release yet, odd answer: "couldn't check"
                self.events.put(("app_latest", None, None, str(e), None, None))

        threading.Thread(target=work, daemon=True).start()

    def _app_checked(self, version, page, err, setup_url=None, notes=None):
        if version is None:
            LOG.info("app update check failed: %s", err)
            self.app_update = ("offline",)
        elif appinfo.is_newer(version, APP_VERSION):
            self.app_update = ("available", version, page)
            self.app_release = {"setup_url": setup_url, "notes": list(notes or [])}
            if INSTALLED and setup_url and not (self.app_dl[0] in ("downloading", "ready")
                                                and self.app_dl[1] == version):
                self._download_update()
        else:
            self.app_update = ("current",)
        self._render_engine()

    # ------------------------------------------- app updates (installed) --- #
    def _download_update(self):
        """Fetch the new version's installer in the background; About then offers "Restart to update"."""
        if self.app_update[0] != "available" or not self.app_release.get("setup_url"):
            return
        if self.app_dl[0] == "downloading":
            return
        v, url = self.app_update[1], self.app_release["setup_url"]
        dest = os.path.join(tempfile.gettempdir(), f"YT-Downloader-Setup-{v}.exe")
        self.app_dl = ("downloading", v, None)
        self._render_engine()
        LOG.info("downloading app update %s", v)
        last = [0.0]

        def progress(frac):
            now = time.time()
            if now - last[0] >= 0.25:
                last[0] = now
                self.events.put(("app_dl", "downloading", v, frac))

        def work():
            try:
                appinfo.download_file(url, dest, progress)
                self.events.put(("app_dl", "ready", v, dest))
            except Exception as e:  # noqa: BLE001
                self.events.put(("app_dl", "failed", v, str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _app_dl_event(self, state, version, value):
        if self.app_dl[0] in ("ready", "failed") and state == "downloading":
            return  # a late progress tick
        if state != "downloading":
            LOG.info("app update %s: %s %s", version, state, value)
        self.app_dl = (state, version, value)
        self._render_engine()

    def show_update_notes(self):
        """ "See what's new" before updating: the new version's items, or its release page if it has none."""
        notes = self.app_release.get("notes") or []
        v = self.app_dl[1] if self.app_dl[0] != "idle" else (self.app_update + (None, None))[1]
        if not notes:
            page = self.app_update[2] if self.app_update[0] == "available" else f"{GITHUB_URL}/releases/latest"
            webbrowser.open(page)
            return
        body = "\n\n".join((f"{n}: {t}" if n else t) for n, t in notes)
        ready = self.app_dl[0] == "ready"
        ConfirmDialog(self.about if self.about is not None and self.about.winfo_exists() else self,
                      f"What's new in {v}", body, "Later" if ready else "Close",
                      "Restart to update" if ready else "Release page",
                      on_confirm=self.restart_to_update if ready else
                      (lambda: webbrowser.open(self.app_update[2] if self.app_update[0] == "available"
                                               else f"{GITHUB_URL}/releases/latest")))

    def restart_to_update(self):
        if self.app_dl[0] != "ready":
            return
        busy = self._busy_rows()
        if busy or self.active is not None:
            ConfirmDialog(self, "Update while downloading?",
                          "Downloads that are running or waiting stop, and their unfinished files are removed. "
                          "YT Downloader opens again by itself in about a minute.",
                          "Keep downloading", "Update now", on_confirm=self._run_update)
            return
        self._run_update()

    def _run_update(self):
        path = self.app_dl[2]
        try:
            # /UPDATE: the installer skips its welcome page, waits for this window to close, installs over
            # this copy and opens the new version. Started on its own so it outlives this process.
            subprocess.Popen([path, "/UPDATE"], close_fds=True,
                             creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                             | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        except OSError as e:
            LOG.warning("could not start the installer: %s", e)
            self.app_dl = ("failed", self.app_dl[1], str(e))
            self._render_engine()
            return
        LOG.info("restarting to update to %s", self.app_dl[1])
        self._quit_now()

    def _engine_checked(self, latest, err):
        if self.engine_state == "updating":
            return
        if latest is None:
            LOG.info("engine update check failed: %s", err)
            self._set_engine("offline")
            return
        self.engine_latest = latest
        self._set_engine("available" if appinfo.is_newer(latest, self.engine_installed) else "current")

    def _update_engine(self):
        if getattr(sys, "frozen", False) or self.engine_state == "updating":
            return
        if self.active is not None or self._busy_rows():
            self.engine_msg = ("Wait until the downloads finish, then update the engine.", AMBER)
            self._render_engine()
            return
        self._set_engine("updating")
        py = sys.executable

        def work():
            no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            try:
                r = subprocess.run([py, "-m", "pip", "install", "-U", "-q", "yt-dlp[default]", "deno"],
                                   capture_output=True, text=True, timeout=300, creationflags=no_window)
                if r.returncode != 0:
                    why = (r.stderr.strip().splitlines() or ["unknown reason"])[-1][:160]
                    self.events.put(("update", False, why, None))
                    return
                # This window still has the old engine loaded; ask a fresh Python which version is installed now.
                v = subprocess.run([py, "-c", "import yt_dlp; print(yt_dlp.version.__version__)"],
                                   capture_output=True, text=True, timeout=60, creationflags=no_window)
                self.events.put(("update", True, "", v.stdout.strip() or None))
            except Exception as e:  # noqa: BLE001
                self.events.put(("update", False, str(e), None))

        threading.Thread(target=work, daemon=True).start()

    def _engine_updated(self, ok, why, version):
        if not ok:
            LOG.warning("engine update failed: %s", why)
            self._set_engine("failed", (f"The update didn't work: {why}", RED))
            return
        if version:
            self.engine_installed = version
            self.foot_lbl.configure(text=f"YT Downloader v{APP_VERSION}  ·  yt-dlp {version}", text_color=MUTED)
        LOG.info("engine updated to %s", version)
        self._set_engine("updated")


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
