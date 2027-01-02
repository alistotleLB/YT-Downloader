"""YT Downloader — paste a link, pick a quality, download. Powered by yt-dlp."""
from __future__ import annotations

APP_VERSION = "1.9.2"  # the one place the version is written
GITHUB_REPO = "alistotleLB/YT-Downloader"
GITHUB_URL = f"https://github.com/{GITHUB_REPO}"

import dataclasses
import glob
import hashlib
import uuid
import json
import os
import queue
import re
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
import tkinter.font as tkfont
import webbrowser

import customtkinter as ctk
import yt_dlp
from PIL import Image

import appinfo
import engine
import parts as parts_mod
import winjob
from engine import Job, Options

LOOKUP_TIMEOUT = 60  # seconds before a lookup is abandoned
SETTINGS_VERSION = 1
BUSY = ("queued", "fetching", "downloading", "processing")
PARALLEL = 2  # downloads running at the same time
# Playlist downloads are switched off: a playlist link shows a warning, and a video link with list= downloads
# that one video. The playlist code stays; True switches it on.
PLAYLISTS = False
NO_PLAYLISTS = "Downloading playlists is not supported yet."
HELD_DOWNLOAD = "Updating the engine. Your download starts when that's done."

# --------------------------------------------------------------------------- #
# Look & feel
# --------------------------------------------------------------------------- #
# Dark neutral with one amber accent. Amber is for actions, selection and
# progress; status colours always come with words. "Needs you" is orange so it never reads as progress.
BG = "#141619"          # window
HEAD = "#16181A"        # top bar
CARD = "#1C1F21"        # the "New download" panel, dialogs
CARD2 = "#26292C"       # secondary buttons
FIELD = "#17191B"       # inputs and menus
FIELD_BORDER = "#3E4144"
BORDER = "#2B2E31"      # hover fills, panel edges
SEP = "#313336"         # lines between downloads and under the tabs
TRACK = "#3A3B3D"       # empty part of a progress bar
TEXT = "#F2F3F5"
SUB = "#C3C6CB"         # second line of a row: format, size, speed
MUTED = "#8E939B"
ACCENT = "#FFB020"
ACCENT_HOVER = "#F0A010"
ON_ACCENT = "#1A1406"   # text on amber
GREEN = "#5AD27A"
AMBER = "#FF8F4F"       # needs you (engine update available, warnings)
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
    ("url_box", "Paste a YouTube or TikTok link here. The app looks the video up straight away."),
    ("res_field", "Pick the resolution and format. Once a link is in, these lists show what that video really offers."),
    ("dl_btn", "Press Add to queue. Two downloads run at once; the others wait their turn."),
    ("qwrap", "Your downloads show up here. Pause or cancel one at any time; the folder button opens a finished one."),
]


def font(size=13, weight="normal"):
    return ctk.CTkFont(family=FONT, size=size, weight=weight)


APP_DIR = engine.app_dir()
# Test-only switch (ignored in the built .exe): keep settings and log in a test folder, not the real ones.
_TEST_DATA = os.environ.get("YTDL_TEST_DATA_DIR") if not getattr(sys, "frozen", False) else None
# Test-only switch (tests\visual.py sets it, also for the built .exe): every window of ours opens behind
# the user's windows without taking the keyboard, and never raises itself, so tests run while someone works.
TEST_BEHIND = os.environ.get("YTDL_TEST_BEHIND") == "1"


def open_behind(win) -> None:
    """Test runs: each time the window appears it is see-through, goes to the bottom of the window stack
    without being activated, then shows. Screenshots of covered windows are taken with PrintWindow."""
    def mapped(e):
        if e.widget is not win:
            return
        try:
            win.attributes("-alpha", 0.0)
            import ctypes
            hwnd = int(win.wm_frame(), 16)
            ctypes.windll.user32.SetWindowPos(hwnd, 1, 0, 0, 0, 0, 0x13)  # HWND_BOTTOM; NOSIZE|NOMOVE|NOACTIVATE
            win.after(30, lambda: win.winfo_exists() and win.attributes("-alpha", 1.0))
        except Exception:  # noqa: BLE001 - a test aid must never break the window
            pass
    try:
        win.attributes("-alpha", 0.0)
    except Exception:  # noqa: BLE001
        return
    win.bind("<Map>", mapped, add="+")


if TEST_BEHIND:
    _toplevel_init = tk.Toplevel.__init__

    def _toplevel_init_behind(self, *a, **k):
        _toplevel_init(self, *a, **k)
        open_behind(self)
    tk.Toplevel.__init__ = _toplevel_init_behind


def raise_window(win, focus: bool = False) -> None:
    """Bring one of our windows to the front (and give it the keyboard). Never in test runs."""
    if TEST_BEHIND:
        return
    win.lift()
    if focus:
        win.focus_force()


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
QUEUE_PATH = os.path.join(DATA_DIR, "queue.json")  # the Downloads list, so it survives a restart
THUMB_DIR = os.path.join(DATA_DIR, "thumbs")  # the list's pictures (small JPEGs)
QUEUE_MAX = 300  # finished, failed and cancelled rows kept between starts (newest); the others are always kept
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


SETTING_TYPES = {"out_dir": str, "mode": str, "quality": str, "codec": str, "audio_format": str,
                 "audio_bitrate": str, "playlist": bool, "subtitles": bool, "sub_langs": list, "cookies": str,
                 "date_in_name": bool, "tour_seen": bool, "last_version_seen": str}


def _usable(value, kind) -> bool:
    if not isinstance(value, kind):
        return False
    if kind is str:  # a path or name the system can take
        return "\0" not in value and not any("\ud800" <= c <= "\udfff" for c in value)
    return True


def load_settings() -> dict:
    """A value of the wrong type is dropped here and every value is checked again where it's used, so a damaged
    or older file just falls back to defaults."""
    try:
        with open(SETTINGS_PATH, "r", encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {}
    except Exception:  # noqa: BLE001
        LOG.warning("settings.json could not be read; using defaults")
        return {}
    if not isinstance(data, dict):
        return {}
    for key, kind in SETTING_TYPES.items():
        if key in data and not _usable(data[key], kind):
            LOG.warning("settings.json: %s is not usable; using the default", key)
            del data[key]
    if "sub_langs" in data:
        data["sub_langs"] = [c for c in data["sub_langs"] if isinstance(c, str)]
    return data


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
# Icons, pictures and small widgets
# --------------------------------------------------------------------------- #
ICON_DIR = os.path.join(getattr(sys, "_MEIPASS", APP_DIR), "assets", "icons")  # Lucide (ISC), white 96 px
_icons: dict = {}


def icon(name: str, size: int = 18, color: str = TEXT):
    """A Lucide line icon in one colour, or None if the file is missing (the button then shows words only)."""
    key = (name, size, color)
    if key not in _icons:
        try:
            src = Image.open(os.path.join(ICON_DIR, name + ".png")).convert("RGBA")
            im = Image.new("RGBA", src.size, color)
            im.putalpha(src.getchannel("A"))
            _icons[key] = ctk.CTkImage(light_image=im, dark_image=im, size=(size, size))
        except Exception:  # noqa: BLE001
            _icons[key] = None
    return _icons[key]


def _hex(c: str) -> tuple:
    return tuple(int(c[i:i + 2], 16) for i in (1, 3, 5))


_fonts: dict = {}


def _pil_font(px: int):
    """Segoe UI Semibold for text drawn into pictures (the duration badge); any bold sans elsewhere."""
    if px not in _fonts:
        from PIL import ImageFont
        f = None
        for name in ("seguisb.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf"):
            try:
                f = ImageFont.truetype(name, px)
                break
            except OSError:
                continue
        _fonts[px] = f or ImageFont.load_default()
    return _fonts[px]


def card_picture(img, size: tuple, radius: int, behind: str, duration=None, badge: int = 13):
    """A picture filling `size` (cropped to fit) with rounded corners (painted in the colour `behind` them) and, when known, the
    video's length in a dark badge at the bottom right, as in the mockup. Drawn at 2x for sharp text."""
    from PIL import ImageDraw
    w, h = size[0] * 2, size[1] * 2
    if img is None:
        pic = Image.new("RGB", (w, h), FIELD)
    else:
        from PIL import ImageOps
        pic = ImageOps.fit(img.convert("RGB"), (w, h), Image.LANCZOS)  # fill the box, crop what's over
    if duration:
        d = ImageDraw.Draw(pic, "RGBA")
        f = _pil_font(badge * 2)
        text = duration if isinstance(duration, str) else engine.fmt_duration(duration)
        l, t, r, b = d.textbbox((0, 0), text, font=f)
        pw, ph = badge * 2 // 2 + 2, badge * 2 // 3
        bw, bh = (r - l) + 2 * pw, (b - t) + 2 * ph
        x1, y1 = w - 12, h - 12
        d.rounded_rectangle((x1 - bw, y1 - bh, x1, y1), radius=10, fill=(14, 14, 16, 225))
        d.text((x1 - bw + pw - l, y1 - bh + ph - t), text, font=f, fill=(250, 250, 250))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle((0, 0, w - 1, h - 1), radius=radius * 2, fill=255)
    out = Image.new("RGB", (w, h), _hex(behind))
    out.paste(pic, (0, 0), mask)
    return ctk.CTkImage(light_image=out, dark_image=out, size=size)


def menu(widget, items) -> list:
    """A menu's items (shown by popup()): (label, command) | ("-",) separator | ("#", text) section heading |
    (label, var, command) tick box (the menu stays open, so several can be ticked) | (label, var, value,
    command) one choice of several | (label, None) greyed-out line | (label, command, "selected") the
    current choice, ticked."""
    return items


class _MenuRow:
    """One choosable line of a PopupMenu (cget("text") as on a button, for tests)."""

    def __init__(self, text, top, bottom, item):
        self.text, self.top, self.bottom, self.item = text, top, bottom, item

    def cget(self, what):
        return self.text if what == "text" else None


class PopupMenu(tk.Toplevel):
    """A menu drawn in the app's own look (Windows' menus can't take its colours, corners or icons):
    a rounded dark panel, amber ticks, a hover fill. Closes on a choice, Esc, a click elsewhere or when the
    window moves. Up/Down and Enter work too.

    The whole menu is one canvas with one prepared background picture, so it appears in a single paint;
    a menu made of customtkinter buttons visibly drew itself line by line on Windows."""
    current = None  # the one open menu
    _cache: dict = {}  # prepared pictures: (kind, size, scale) -> PhotoImage

    def __init__(self, owner, items, under, align="left", width=None):
        super().__init__(owner)
        self.withdraw()  # built and placed out of sight, then shown where it belongs
        PopupMenu.current = self
        self.owner = owner
        self.overrideredirect(True)
        self.under = under
        self._items = items
        key = "#010203"  # painted see-through on Windows, so the panel's rounded corners show
        win = sys.platform == "win32"
        self.configure(bg=key if win else CARD2)
        if win:
            try:
                self.wm_attributes("-transparentcolor", key)
            except tk.TclError:
                pass
        self._sc = sc = ctk.ScalingTracker.get_widget_scaling(owner)
        self._font = (FONT, -round(14 * sc))
        self._head_font = (FONT, -round(12 * sc))
        self.rows: list = []  # (_MenuRow, action) for mouse and keyboard
        self._hot = -1
        w, h = self._layout(width)
        self.canvas = tk.Canvas(self, width=w, height=h, bg=key if win else CARD2, highlightthickness=0, bd=0)
        self.canvas.pack()
        self._draw(w, h, key if win else CARD2)
        self.canvas.bind("<Motion>", lambda e: self._hover(self._row_at(e.y)))
        self.canvas.bind("<Leave>", lambda e: self._hover(-1))
        self.canvas.bind("<ButtonRelease-1>", self._click)
        self.bind("<Escape>", lambda e: self.close())
        self.bind("<Up>", lambda e: self._move(-1))
        self.bind("<Down>", lambda e: self._move(1))
        self.bind("<Return>", lambda e: self._enter())
        self._pos = self._place(under, align, w, h)
        self.deiconify()
        # Windows can put a borderless window at the screen's corner when it first appears: place it again
        # once it is on screen.
        self.after(0, self._replace)
        self.after(30, self._replace)
        raise_window(self)
        self.focus_set()

    def _replace(self):
        try:
            self.geometry(self._pos)
        except tk.TclError:
            pass

    # -- layout and drawing --
    def _px(self, v):
        return round(v * self._sc)

    def _layout(self, width):
        """Work out each line's place; returns the menu's size in pixels."""
        f, hf = tkfont.Font(font=self._font), tkfont.Font(font=self._head_font)
        self._any_tick = any(len(it) >= 3 for it in self._items)
        self._text_x = self._px(6 + 12) + (self._px(18 + 8) if self._any_tick else 0)
        widest = self._px(width or 200)
        y = self._px(6)
        self._lines = []  # (kind, top, bottom, item)
        for it in self._items:
            if it[0] == "-":
                self._lines.append(("sep", y, y + self._px(11), it))
                y += self._px(11)
            elif it[0] == "#":
                self._lines.append(("head", y, y + self._px(26), it))
                widest = max(widest, hf.measure(it[1]) + self._px(32))
                y += self._px(26)
            else:
                self._lines.append(("row", y, y + self._px(34), it))
                widest = max(widest, self._text_x + f.measure(it[0]) + self._px(22))
                y += self._px(34)
        return widest, y + self._px(6)

    def _picture(self, kind, w, h, back):
        """The panel (rounded, with its border) or the hover fill, drawn smooth at 3x and cached."""
        k = (kind, w, h, back, self._sc)
        if k not in PopupMenu._cache:
            from PIL import ImageDraw, ImageTk
            m = 3
            im = Image.new("RGB", (w * m, h * m), _hex(back))
            d = ImageDraw.Draw(im)
            if kind == "panel":
                d.rounded_rectangle((0, 0, w * m - 1, h * m - 1), radius=self._px(10) * m, fill=_hex(CARD2),
                                    outline=_hex(FIELD_BORDER), width=max(1, self._px(1)) * m)
            else:
                d.rounded_rectangle((0, 0, w * m - 1, h * m - 1), radius=self._px(6) * m, fill=_hex(BORDER))
            PopupMenu._cache[k] = ImageTk.PhotoImage(im.resize((w, h), Image.LANCZOS))
        return PopupMenu._cache[k]

    def _tick(self):
        size = self._px(18)
        k = ("tick", size, self._sc)
        if k not in PopupMenu._cache:
            from PIL import ImageTk
            try:
                src = Image.open(os.path.join(ICON_DIR, "check.png")).convert("RGBA").resize((size, size),
                                                                                            Image.LANCZOS)
                im = Image.new("RGBA", src.size, ACCENT)
                im.putalpha(src.getchannel("A"))
                PopupMenu._cache[k] = ImageTk.PhotoImage(im)
            except Exception:  # noqa: BLE001 - a missing icon file: no tick picture
                PopupMenu._cache[k] = None
        return PopupMenu._cache[k]

    def _draw(self, w, h, back):
        c = self.canvas
        c.create_image(0, 0, image=self._picture("panel", w, h, back), anchor="nw")
        pad = self._px(6)
        self._hover_item = None
        self._hover_size = (w - 2 * pad, self._px(34))
        self._ticks = {}
        for kind, top, bottom, it in self._lines:
            mid = (top + bottom) // 2
            if kind == "sep":
                c.create_line(self._px(10), mid, w - self._px(10), mid, fill=SEP)
            elif kind == "head":
                c.create_text(self._px(16), mid + self._px(1), text=it[1], anchor="w", font=self._head_font,
                              fill=MUTED)
            else:
                label = it[0]
                if len(it) == 4:  # one choice of several
                    var, value, cmd = it[1], it[2], it[3]
                    action = (lambda var=var, value=value, cmd=cmd: (var.set(value), cmd and cmd()), True)
                elif len(it) == 3 and it[2] == "selected":
                    action = (it[1], True)
                elif len(it) == 3:  # tick box: stays open
                    var, cmd = it[1], it[2]
                    action = (lambda var=var, cmd=cmd: (var.set(not var.get()), cmd and cmd()), False)
                else:
                    action = (it[1], True) if it[1] is not None else None
                c.create_text(self._text_x, mid, text=label, anchor="w", font=self._font,
                              fill=TEXT if action else MUTED, tags=("label",))
                if action:
                    row = _MenuRow(label, top, bottom, it)
                    self.rows.append((row, action))
                    if self._any_tick:
                        self._ticks[id(row)] = c.create_image(self._px(6 + 10), mid, anchor="w")
        self._refresh_ticks()

    def _row_at(self, y):
        for i, (r, _a) in enumerate(self.rows):
            if r.top <= y < r.bottom:
                return i
        return -1

    def _hover(self, i):
        if i == self._hot:
            return
        self._hot = i
        c = self.canvas
        if i < 0:
            if self._hover_item is not None:
                c.itemconfigure(self._hover_item, state="hidden")
            return
        r = self.rows[i][0]
        if self._hover_item is None:
            w, h = self._hover_size
            self._hover_item = c.create_image(self._px(6), r.top, anchor="nw",
                                              image=self._picture("hover", w, h, CARD2))
            c.tag_lower(self._hover_item, "label")
            for t in self._ticks.values():
                c.tag_raise(t)
        c.coords(self._hover_item, self._px(6), r.top)
        c.itemconfigure(self._hover_item, state="normal")

    def _click(self, e):
        i = self._row_at(e.y)
        if 0 <= i < len(self.rows) and 0 <= e.x < self.canvas.winfo_width():
            self._choose(*self.rows[i])

    def _choose(self, row, action):
        fn, closes = action
        if closes:
            self.close()
            if fn:
                fn()
        else:
            fn()
            self._refresh_ticks()

    def _refresh_ticks(self):
        """Show the ticks as the choices stand now (also after a tick box changes, without closing)."""
        tick = self._tick()
        for row, _a in self.rows:
            it = row.item
            if len(it) == 4:
                on = it[1].get() == it[2]
            elif len(it) == 3:
                on = it[2] == "selected" or bool(it[1].get())
            else:
                on = False
            t = self._ticks.get(id(row))
            if t is not None:
                self.canvas.itemconfigure(t, image=tick if on and tick else "")

    def _place(self, under, align, w, h):
        x = under.winfo_rootx() if align == "left" else under.winfo_rootx() + under.winfo_width() - w
        y = under.winfo_rooty() + under.winfo_height() + 4
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        if y + h > sh - 8:  # no room below: open upwards
            y = under.winfo_rooty() - h - 4
        x = max(8, min(x, sw - w - 8))
        pos = f"{w}x{h}+{x}+{max(8, y)}"
        self.geometry(pos)
        return pos

    def _move(self, step):
        if self.rows:
            self._hover((self._hot + step) % len(self.rows) if self._hot >= 0 or step > 0 else len(self.rows) - 1)

    def _enter(self):
        if 0 <= self._hot < len(self.rows):
            self._choose(*self.rows[self._hot])

    def close(self):
        if PopupMenu.current is self:
            PopupMenu.current = None
        try:
            self.destroy()
        except tk.TclError:
            pass


def popup(items, under, align="left", width=None) -> None:
    """Open a menu just below a widget (lined up with its left edge, or its right edge for align='right').
    It opens a moment later, after the click that asked for it has finished: that same click would
    otherwise count as a click elsewhere and close it straight away. PopupMenu.current is the open one."""
    close_popup()

    def show():
        try:
            PopupMenu(under, items, under, align, width)
        except tk.TclError:  # the widget went away meanwhile
            pass
    under.after(1, show)


def close_popup(_event=None) -> None:
    if PopupMenu.current is not None:
        PopupMenu.current.close()


def icon_button(master, name, command, size=20, color=TEXT, width=38, words=""):
    """A square button with only a standard icon (pause, folder, more). Shows `words` if the icon file
    is missing."""
    img = icon(name, size, color)
    return ctk.CTkButton(master, text="" if img else (words or name), image=img, width=width, height=width,
                         corner_radius=8, fg_color="transparent", hover_color=CARD2, text_color=TEXT,
                         font=font(12), command=command)


class Field(ctk.CTkFrame):
    """A bordered box that looks like an input and works like a button: an optional icon, its text, and a
    chevron. Used for the Resolution / Format / Subtitles / Destination choices. Space or Enter opens it."""

    def __init__(self, master, text="", command=None, icon_name=None, chevron="chevron-down", height=40):
        super().__init__(master, fg_color=FIELD, border_width=1, border_color=FIELD_BORDER, corner_radius=8,
                         height=height)
        self.pack_propagate(False)
        self.command, self.enabled = command, True
        self._icon_name, self._chev_name = icon_name, chevron
        self.icon_lbl = None
        if icon_name:
            self.icon_lbl = ctk.CTkLabel(self, text="", image=icon(icon_name, 20, TEXT), width=22)
            self.icon_lbl.pack(side="left", padx=(12, 0))
        self.chev = ctk.CTkLabel(self, text="", image=icon(chevron, 18, TEXT), width=20)
        self.chev.pack(side="right", padx=(4, 10))
        self.lbl = ctk.CTkLabel(self, text=text, font=font(14), text_color=TEXT, anchor="w")
        self.lbl.pack(side="left", fill="x", expand=True, padx=(12 if not icon_name else 10, 0))
        tk.Frame.configure(self, takefocus=1)
        for w in (self, self.lbl, self.chev, self.icon_lbl, self._canvas):
            if w is None:
                continue
            w.bind("<Button-1>", self._click, add="+")
            w.bind("<Enter>", lambda e: self._hover(True), add="+")
            w.bind("<Leave>", lambda e: self._hover(False), add="+")
        self.bind("<FocusIn>", lambda e: self.configure(border_color=ACCENT))
        self.bind("<FocusOut>", lambda e: self.configure(border_color=FIELD_BORDER))
        self.bind("<space>", self._click)
        self.bind("<Return>", self._click)

    def _hover(self, on):
        if self.enabled and self.focus_get() is not self:
            self.configure(border_color="#5A5E62" if on else FIELD_BORDER)

    def _click(self, _e=None):
        if self.enabled and self.command:
            self.command()
        return "break"

    def set(self, text):
        self.lbl.configure(text=text)

    def get(self) -> str:
        return self.lbl.cget("text")

    def set_enabled(self, on: bool):
        self.enabled = on
        color = TEXT if on else SUB
        self.lbl.configure(text_color=color)
        self.chev.configure(image=icon(self._chev_name, 18, TEXT if on else FIELD))  # nothing to open: not seen
        if self.icon_lbl is not None:
            self.icon_lbl.configure(image=icon(self._icon_name, 20, color))


def keys_too(btn):
    """Let the keyboard reach a button: Tab goes to it (white border), Space or Enter presses it."""
    tk.Frame.configure(btn, takefocus=1)
    normal = btn.cget("border_width"), btn.cget("border_color")
    tk.Misc.bind(btn, "<FocusIn>", lambda e: btn.configure(border_width=2, border_color=TEXT))
    tk.Misc.bind(btn, "<FocusOut>", lambda e: btn.configure(border_width=normal[0], border_color=normal[1]))
    for key in ("<space>", "<Return>"):
        tk.Misc.bind(btn, key, lambda e: (btn.invoke(), "break")[1])
    return btn


class Timeline(tk.Canvas):
    """The whole video as a strip of small pictures, with a frame around each part. The chosen part has two
    grips to drag; its middle moves it whole. Keyboard: Tab goes from the start grip to the end grip, the arrow
    keys move it one second (with Shift a tenth). `changed(what)` is called after every change; the list of
    parts is the app's own and is edited in place."""
    HEIGHT = 52
    GRIP = 11

    def __init__(self, master, changed, before=lambda: None):
        super().__init__(master, bg=CARD, bd=0, highlightthickness=0, takefocus=1)
        self.changed, self.before = changed, before  # before(): a press is coming, take over typed times first
        self.duration, self.parts, self.frames = 0.0, [], None
        self.active, self.handle = 0, "in"
        self._base = self._dim = self._shot = self._drag = self._under = None
        self.bind("<Configure>", lambda e: self.new_pictures())
        self.bind("<Button-1>", self._press)
        self.bind("<B1-Motion>", self._move)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Motion>", self._hover)
        self.bind("<FocusIn>", lambda e: self.draw())
        self.bind("<FocusOut>", lambda e: self.draw())
        self.bind("<Tab>", lambda e: self._tab("in", "out"))
        self.bind("<Shift-Tab>", lambda e: self._tab("out", "in"))
        for key, by in (("Left", -1), ("Right", 1), ("Shift-Left", -0.1), ("Shift-Right", 0.1)):
            self.bind(f"<{key}>", lambda e, by=by: self.nudge(by))

    @property
    def dragging(self) -> bool:
        return self._drag is not None

    def load(self, duration, parts, frames):
        self.duration, self.parts, self.frames = duration, parts, frames
        self.active = min(self.active, len(parts) - 1)
        self.new_pictures()

    # ---- where things are (in real pixels)
    def _s(self) -> float:
        return ctk.ScalingTracker.get_widget_scaling(self.master)

    def _grip(self) -> int:
        return round(self.GRIP * self._s())

    def _x(self, sec) -> int:
        g = self._grip()
        return g + round(sec / self.duration * (self.winfo_width() - 2 * g))

    def _sec(self, x) -> float:
        g = self._grip()
        return (x - g) / max(1, self.winfo_width() - 2 * g) * self.duration

    def limits(self) -> tuple:
        """How far the chosen part can reach: up to its neighbours."""
        i = self.active
        return (self.parts[i - 1][1] if i else 0.0,
                self.parts[i + 1][0] if i + 1 < len(self.parts) else self.duration)

    def _hit(self, x):
        """(part, "in" | "out" | "move") at x; the chosen part first, its grips before its middle."""
        g, near = self._grip(), round(5 * self._s())
        order = [self.active] + [i for i in range(len(self.parts)) if i != self.active]
        for i in order:
            a, b = (self._x(t) for t in self.parts[i])
            inside = min(near, (b - a) // 3)  # a narrow part keeps a middle
            if a - g - near <= x <= a + inside:
                return i, "in"
            if b - inside <= x <= b + g + near:
                return i, "out"
            if a < x < b:
                return i, "move"
        return None

    # ---- moving
    def _snap(self, sec) -> float:
        if sec >= self.duration:  # the real end, also when it isn't a round number
            return self.duration
        return float(round(sec)) if self.duration > 300 else round(sec, 1)

    def _set(self, what, sec) -> bool:
        p, (lo, hi), least = self.parts[self.active], self.limits(), parts_mod.MIN_PART
        was = list(p)
        if what == "in":
            p[0] = max(lo, min(sec, p[1] - least))
        elif what == "out":
            p[1] = min(hi, max(sec, p[0] + least))
        else:
            size = p[1] - p[0]
            p[0] = max(lo, min(sec, hi - size))
            p[1] = p[0] + size
        return p != was

    def choose(self, handle, part=None):
        """Make this end of this part the one the keys move and the picture shows."""
        if self.parts and (handle, self.active if part is None else part) != (self.handle, self.active):
            self.handle, self.active = handle, self.active if part is None else part
            self.changed("choose")

    def nudge(self, by):
        if self.parts:
            p = self.parts[self.active]
            if self._set(self.handle, round(p[self.handle == "out"] + by, 1)):
                self.changed(self.handle)
        return "break"

    def _tab(self, here, there):
        """From grip to grip and on to the next part; after the last one, out of the timeline."""
        step = 1 if here == "in" else -1
        if self.handle == here:
            self.choose(there)
        elif 0 <= self.active + step < len(self.parts):
            self.choose(here, self.active + step)
        else:
            return None
        return "break"

    def _press(self, e):
        self.before()
        self.focus_set()
        hit = self._hit(e.x) if self.parts else None
        if hit is None:
            return
        part, what = hit
        other = part != self.active
        # Short parts close together lie under the chosen one's grips: a click there (no drag) gets to them.
        self._under = None if other else self._covered(e.x)
        self.active = part
        if what != "move":
            self.handle = what
        elif other:
            self.handle = "in"
        p = self.parts[part]
        self._drag = (what, e.x - self._x(p[1] if what == "out" else p[0]))
        self.changed("choose")

    def _move(self, e):
        if self._drag is None:
            return
        what, off = self._drag
        self._under = None  # a drag, not a click
        if self._set(what, self._snap(self._sec(e.x - off))):
            self.changed(what)

    def _covered(self, x):
        near = round(5 * self._s())
        for i in [*range(self.active + 1, len(self.parts)), *range(self.active)]:
            a, b = (self._x(t) for t in self.parts[i])
            if a - near <= x <= b + near:
                return i
        return None

    def _release(self, _e):
        self._drag, under, self._under = None, self._under, None
        if under is not None:
            self.choose("in", under)

    def _hover(self, e):
        hit = self._hit(e.x) if self.parts else None
        want = "" if hit is None else ("sb_h_double_arrow" if hit[1] != "move" else
                                       "fleur" if hit[0] == self.active else "hand2")
        if want != self.cget("cursor"):
            self.configure(cursor=want)

    # ---- drawing
    def new_pictures(self):
        self._base = None
        self.draw()

    def _strip(self, w, h):
        """The strip without any frames: as many pictures as fit side by side, each from its own moment."""
        from PIL import ImageOps
        strip = Image.new("RGB", (w, h), "#3A3D41")
        if self.frames is None or not self.frames.possible:
            return strip
        first = self.frames.at(0)
        wide = max(8, round(h * (first.width / first.height if first is not None else 16 / 9)))
        n = max(1, round(w / wide))
        for i in range(n):
            x0, x1 = i * w // n, (i + 1) * w // n
            im = self.frames.at((i + 0.5) / n * self.duration)
            if im is not None:
                strip.paste(ImageOps.fit(im, (x1 - x0, h), Image.LANCZOS), (x0, 0))
        return strip

    def _grip_picture(self, side, w, h, lit):
        """An amber grip with its outer corners rounded; white when the keys move it."""
        from PIL import ImageDraw
        k = 4
        im = Image.new("L", (w * k, h * k), 0)
        r = round(5 * self._s()) * k
        ImageDraw.Draw(im).rounded_rectangle((0, 0, w * k - 1, h * k - 1), r, fill=255,
                                             corners=(side == "in", side == "out", side == "out", side == "in"))
        body = Image.new("RGB", (w * k, h * k), "#FFFFFF" if lit else ACCENT)
        d, lw, lh = ImageDraw.Draw(body), max(k, round(1.5 * self._s() * k)), h * k // 3
        cx, y0 = w * k // 2, (h * k - lh) // 2
        d.rounded_rectangle((cx - lw, y0, cx + lw, y0 + lh), lw, fill=ON_ACCENT)
        return body.resize((w, h), Image.LANCZOS), im.resize((w, h), Image.LANCZOS)

    def draw(self):
        from PIL import ImageDraw, ImageTk
        w, h = self.winfo_width(), self.winfo_height()
        if w < 60 or h < 20 or not self.parts or not self.duration:
            return
        g, line = self._grip(), max(2, round(3 * self._s()))
        if self._base is None or self._base.size != (w - 2 * g, h - 2 * line):
            self._base = self._strip(w - 2 * g, h - 2 * line)
            self._dim = Image.blend(self._base, Image.new("RGB", self._base.size, CARD), 0.68)
        pic = Image.new("RGB", (w, h), CARD)
        d = ImageDraw.Draw(pic)
        d.rectangle((0, line, w - 1, h - line - 1), fill="#25282B")  # room for the grips at both ends
        pic.paste(self._dim, (g, line))
        spans = [(self._x(a), max(self._x(b), self._x(a) + 1)) for a, b in self.parts]
        for i, (a, b) in enumerate(spans):
            pic.paste(self._base.crop((a - g, 0, b - g, h - 2 * line)), (a, line))
            if i != self.active:
                wide = max(0, round(9 * self._s()) - (b - a))  # a short part of a long video: still a box to click
                a, b = a - wide // 2, b + wide - wide // 2
                d.rectangle((a, line, b - 1, h - line - 1), outline=ACCENT, width=max(1, line - 1))
        a, b = spans[self.active]
        d.rectangle((a, 0, b - 1, line - 1), fill=ACCENT)
        d.rectangle((a, h - line, b - 1, h - 1), fill=ACCENT)
        focus = self.focus_get_safe()
        for side, x in (("in", a - g), ("out", b)):
            body, mask = self._grip_picture(side, g, h, focus and side == self.handle)
            pic.paste(body, (x, 0), mask)
        self._shot = ImageTk.PhotoImage(pic, master=self)
        self.delete("all")
        self.create_image(0, 0, image=self._shot, anchor="nw")

    def focus_get_safe(self) -> bool:
        try:
            return self.focus_get() is self
        except KeyError:
            return False


# --------------------------------------------------------------------------- #
# Queue row
# --------------------------------------------------------------------------- #
STATUS_COLOR = {
    "queued": MUTED,
    "fetching": ACCENT,
    "downloading": ACCENT,
    "processing": ACCENT,
    "paused": SUB,
    "done": GREEN,
    "error": RED,
    "cancelled": MUTED,
}
ACTIVE = ("fetching", "downloading", "processing")
TABS = {  # tab -> statuses it shows
    "All": None,
    "Active": ACTIVE + ("paused",),
    "Queued": ("queued",),
    "Finished": ("done",),
}


OVER = ("done", "error", "cancelled")
PAGE = 30  # rows shown at once: Windows can't draw a list taller than 32,767 pixels, and a long one opens slowly
PIP_END = 60  # seconds the engine update waits for what pip left running
QUIT_WAIT = engine.CLEANUP_WAIT + 5  # seconds Quit waits for everything that is running, together
SAVE_AGAIN = 10  # seconds until the list is saved again after it didn't work


def within_limit(items: list, over) -> tuple:
    """(kept, dropped) of a list with the oldest first. Only downloads that are over count towards QUEUE_MAX:
    a waiting or paused one is never dropped, however old it is."""
    extra = sum(1 for x in items if over(x)) - QUEUE_MAX
    kept, dropped = [], []
    for x in items:
        if extra > 0 and over(x):
            extra -= 1
            dropped.append(x)
        else:
            kept.append(x)
    return kept, dropped


def read_options(saved, over: bool) -> Options:
    """The options of a saved download, exactly as they were. ValueError when anything in them isn't something the app
    writes: then it can't be told what was to be downloaded. `over`: finished, so it never starts again."""
    opts = Options()
    if not isinstance(saved, dict):
        raise ValueError("no settings")

    def number(x):
        return isinstance(x, (int, float)) and not isinstance(x, bool) and x == x
    for name, usual in dataclasses.asdict(opts).items():
        v = saved.get(name, usual)
        if not (type(v) is type(usual) or (number(v) and (number(usual) or usual is None))
                or (usual is None and isinstance(v, str))):
            raise ValueError(name)
        setattr(opts, name, v)
    if opts.parts:
        for part in opts.parts:
            if not (isinstance(part, list) and len(part) == 2 and all(number(x) for x in part)):
                raise ValueError("parts")
        if parts_mod.clean(opts.parts) != [[round(float(a), 3), round(float(b), 3)] for a, b in opts.parts]:
            raise ValueError("parts")  # out of order, overlapping, too short, too many
    wrong = [name for name, good in {
        "out_dir": os.path.isabs(opts.out_dir),
        "mode": opts.mode in ("video", "audio"),
        "quality": opts.quality in engine.QUALITIES,
        "codec": opts.codec in engine.CODECS,
        "audio_format": opts.audio_format in engine.AUDIO_FORMATS,
        "audio_bitrate": opts.audio_bitrate in engine.AUDIO_BITRATES,
        "cookies": opts.cookies in engine.COOKIE_BROWSERS,
        "sub_langs": all(isinstance(c, str) and c in engine.SUB_LANGS for c in opts.sub_langs),
        "merge": opts.merge in (None, "mp4"),
        "format_id": opts.format_id is None or re.fullmatch(r"[^\s/,()\[\]+]+(\+[^\s/,()\[\]+]+)?", str(opts.format_id)),
        "height": opts.height is None or (number(opts.height) and 0 < opts.height < 100000),
        "family": opts.family is None or isinstance(opts.family, str),
        "tag": not opts.tag or parts_mod.own_tag(f" {opts.tag}]") == opts.tag,
        "playlist": over or not opts.playlist or (PLAYLISTS and not opts.parts),
    }.items() if not good]
    if wrong:
        raise ValueError(", ".join(wrong))
    return opts


def read_entry(e) -> dict:
    """One download from queue.json, read completely before a row is made of it. ValueError when there is no link in
    it. "raw" is the entry itself when its options can't be read: such a row only shows the link, never starts, and is
    saved again as it was."""
    if not isinstance(e, dict) or not isinstance(e.get("url"), str) or not re.match(r"https?://[^\s/]", e["url"]):
        raise ValueError("no link in it")

    def text(name):
        return e[name] if isinstance(e.get(name), str) else ""

    def number(name, most):
        v = e.get(name)
        return v if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v <= most else None
    status, detail, raw = text("status"), text("detail"), None
    try:
        opts = read_options(e.get("opts"), over=status == "done")
        if status not in ("queued", "paused") + OVER:
            status = "error"
            detail = "The app couldn't read how far this download was. Press Try again to download it."
    except ValueError as why:
        LOG.warning("a saved download can't be read (%s), so it isn't started", why)
        opts, raw = Options(), e
        if status not in ("done", "cancelled"):
            status = "error"
            detail = "The app can't read what you chose for this download. Press Try again to choose again."
    files = e.get("files") if isinstance(e.get("files"), list) and raw is None else []
    return {"opts": opts, "url": e["url"], "title": text("title"), "status": status, "detail": detail, "raw": raw,
            "note": text("note"), "size": text("size"), "filepath": text("filepath") or None,
            "thumb": os.path.basename(text("thumb")),
            "key": text("key") if re.fullmatch("[0-9a-f]{32}", text("key")) else None,
            "progress": number("progress", 1) or 0.0, "duration": number("duration", 1e9),
            "files": [f for f in files if isinstance(f, str) and f]}


def still_there(files) -> list:
    """Those of a download's unfinished files that something is left of ("Title [ID code].f137.mp4" and its .part)."""
    return [f for f in files if "]" in f and glob.glob(glob.escape(f[:f.rindex("]") + 1]) + "*")]


class ListInUse(Exception):
    """queue.json can't be read right now, so it must not be replaced either."""


def why_not_saved(e: Exception) -> str:
    if isinstance(e, ListInUse):
        return "another program is using the saved one"
    if isinstance(e, OSError) and (e.errno == 28 or getattr(e, "winerror", None) in (39, 112)):
        return "the disk is full"
    if isinstance(e, PermissionError):
        return "Windows doesn't let the app write to its folder"
    return ""


def fmt_left(sec) -> str:
    """'14 s left', '3 min 20 s left', '1 h 5 min left' (short: it shares a line with the speed)."""
    if sec is None:
        return ""
    sec = max(0, int(sec))
    if sec < 60:
        return f"{sec} s left"
    m, s = divmod(sec, 60)
    if m < 10:
        return f"{m} min {s} s left" if s else f"{m} min left"
    if m < 60:
        return f"{m} min left"
    h, m = divmod(m, 60)
    return f"{h} h {m} min left"


def describe_options(o: Options) -> str:
    """The row's second line before the download starts: 'MP4 · H.264 · 1080p'."""
    if o.mode == "audio":
        fmt = o.audio_format.upper()
        fmt = fmt if o.audio_format == "wav" else f"{fmt} · {o.audio_bitrate} kbps"
        return f"{fmt} · {parts_mod.words(o.parts)}" if o.parts else fmt
    if o.format_id and o.height:
        fam = o.family or ""
        parts = (["MP4", fam] if o.merge == "mp4" else [fam]) + [f"{o.height}p"]
    else:
        cap = engine.QUALITIES.get(o.quality)
        # Above 1080p a site rarely has H.264, so the row doesn't promise it before the download starts.
        mp4 = "MP4 · H.264" if cap and cap <= 1080 else "MP4"
        parts = [mp4 if engine.CODECS.get(o.codec) == "h264" else "Best format",
                 f"up to {cap}p" if cap else "best quality"]
    if o.playlist:
        parts.append("playlist")
    if o.parts:  # always made anew as MP4, whatever it is made from
        parts = ["MP4", next((p for p in parts if p.endswith("p")), ""), parts_mod.words(o.parts)]
    return " · ".join(p for p in parts if p)


def describe_finished(o: Options, detail: str, filepath) -> str:
    """The same line once it is finished: what was really delivered ("Done · 720p60 VP9 · 80 MB"), which can be
    something else than what was asked for. "" when that isn't known."""
    what = next((p.split() for p in (detail or "").split(" · ") if re.match(r"\d+p\d* \S", p)), None)
    if o.mode == "audio" or o.playlist or not what:
        return ""
    size, kind = " ".join(what[:-1]), what[-1]
    if o.parts:
        return " · ".join(("MP4", size, parts_mod.words(o.parts)))
    return " · ".join((["MP4"] if str(filepath or "").lower().endswith(".mp4") else []) + [kind, size])


LEFT_W = 400  # the New download panel
READ_FIRST = "Reading the new link first. Then choose the part."
READ_AGAIN = "Reading the video again. Your parts stay."
# The video was read again and the chosen parts no longer exist on it: Add to queue waits for the user.
PARTS_NO_CUT = "This video can't be cut as it was read now. Click Whole video to add all of it."
PARTS_SHORTER = "The video got shorter, so your parts no longer fit. Choose new ones, or click Whole video."
PARTS_AGAIN = "Choose your parts again, or click Whole video."
TITLE_BAR = 32  # Windows' title bar, in customtkinter's units
COMPACT_SAVES = 80  # more than the tight spacing ever gains (54 to 58), or it would flip back and forth
PREVIEW_W = LEFT_W - 40
CODEC_NAMES = {  # shorter names for the Format box before a video is looked up
    "MP4 · H.264 (best for editing)": "MP4 · H.264",
    "Highest quality · VP9/AV1": "Best · VP9/AV1",
}


def res_key(v: dict) -> str:
    """'2160p', '1080p60', '2160p HDR' for one entry of the video's version list."""
    return f"{v['height']}p{v['fps'] if v.get('fps', 30) > 30 else ''}{' ' + v['hdr'] if v.get('hdr') else ''}"


def fmt_name(v: dict) -> str:
    return f"MP4 · {v['family']}" if v.get("merge") == "mp4" else v["family"]


def group_versions(versions: list) -> dict:
    """Version list -> {resolution: [versions at that resolution, best first]}, highest resolution first."""
    out: dict = {}
    for v in versions:
        out.setdefault(res_key(v), []).append(v)
    return out


def short_path(path: str) -> str:
    """'Downloads / YT Downloader' for the Destination box (the full path is in the folder dialog)."""
    parts = [p for p in os.path.normpath(path or "").replace("\\", "/").split("/") if p]
    return " / ".join(parts[-2:]) if parts else path


class Row(ctk.CTkFrame):
    """One download: picture, title and format, then its progress or result, then its buttons.
    What it shows is built when it first comes on screen (show()), so a long list opens quickly."""
    THUMB = (120, 68)
    _made = 0

    def __init__(self, master, job: Job, on_cancel, on_retry, on_pause=None, on_remove=None,
                 thumb=None, duration=None, size=""):
        super().__init__(master, fg_color="transparent", corner_radius=0)
        self.job = job
        self.status = "queued"
        self.filepath = None
        self.detail_text = ""
        self.note = ""  # one sentence about a finished download, e.g. that a subtitle language doesn't exist
        self.progress = 0.0
        self.live = ""  # the line under the bar: speed and time left, or what it is doing
        self.problem = ""  # why a running download goes on although it was cancelled or paused
        self.raw = None  # its entry in queue.json, when that can't be understood (see read_entry)
        self._on_cancel, self._on_retry = on_cancel, on_retry
        self._on_pause, self._on_remove = on_pause, on_remove
        self.thumb_img, self.duration, self.size = thumb, duration, size
        self.thumb_url_seen = thumb is not None
        self.thumb_size = self.THUMB
        self.key = uuid.uuid4().hex  # names its saved picture
        Row._made += 1
        self.order = -Row._made  # newest first
        self.cleaning = None  # the thread that removes its unfinished files, see App._retry_row
        self.built = False
        self._place = None  # its place in the list while it is shown

    def show(self, place: int, width: int):
        """Put it on screen, at this place in the list."""
        if not self.built:
            self._build()
        self.fit(width)
        if place != self._place:
            self._place = place
            self.grid(row=place, column=0, sticky="ew", padx=(0, 8))

    def hide(self):
        self._place = None
        self.grid_remove()

    def _build(self):
        self.built = True
        job = self.job
        self.grid_columnconfigure(1, weight=1)

        self.pic = ctk.CTkLabel(self, text="", width=self.THUMB[0], height=self.THUMB[1])
        self.pic.grid(row=0, column=0, rowspan=2, padx=(10, 16), pady=12, sticky="w")
        self._draw_pic()

        mid = ctk.CTkFrame(self, fg_color="transparent")
        mid.grid(row=0, column=1, sticky="ew", pady=4)  # a message of two or three lines keeps off the line below
        mid.grid_columnconfigure(0, weight=1)
        self.title_lbl = ctk.CTkLabel(mid, text=self._short(job.title or job.url), font=font(15, "bold"),
                                      text_color=TEXT, anchor="w", justify="left")
        self.title_lbl.grid(row=0, column=0, sticky="ew")
        self.meta = ctk.CTkLabel(mid, text="", font=font(13), text_color=SUB, anchor="w")
        self.meta.grid(row=1, column=0, sticky="ew")
        # A failure says why, in full: wraplength follows the row's width (see fit()).
        self.msg = ctk.CTkLabel(mid, text="", font=font(12), text_color=RED, anchor="w", justify="left",
                                wraplength=420)
        self.msg.grid(row=2, column=0, sticky="ew")
        self.msg.grid_remove()
        self._refresh_meta()

        st = ctk.CTkFrame(self, fg_color="transparent", width=250, height=82)
        st.grid(row=0, column=2, padx=(16, 8), sticky="w")
        st.grid_propagate(False)
        st.grid_columnconfigure(0, weight=1)
        st.grid_rowconfigure((0, 2), weight=1)
        self.prog = ctk.CTkFrame(st, fg_color="transparent")
        self.pct = ctk.CTkLabel(self.prog, text="", font=font(16, "bold"), text_color=TEXT, anchor="w", height=22)
        self.pct.pack(fill="x")
        self.bar = ctk.CTkProgressBar(self.prog, height=8, corner_radius=4, fg_color=TRACK, progress_color=ACCENT,
                                      width=230)
        self.bar.pack(fill="x", pady=(4, 6))
        self._f13, self._f12 = font(13), font(12)
        self.speed = ctk.CTkLabel(self.prog, text="", font=self._f13, text_color=SUB, anchor="w", height=18,
                                  justify="left")
        self.speed.pack(fill="x")
        self.badge = ctk.CTkLabel(st, text="", font=font(15), text_color=TEXT, anchor="w", compound="left")
        self._st = st

        self.act = icon_button(self, "x", self._act, size=20)
        self.act.grid(row=0, column=3, padx=(0, 2))
        self.more = icon_button(self, "ellipsis", self._menu, size=22, words="More")
        self.more.grid(row=0, column=4, padx=(0, 6))
        tk.Frame(self, height=1, bg=SEP, bd=0, highlightthickness=0).grid(row=2, column=0, columnspan=5, sticky="ew")
        self.grid_columnconfigure(3, minsize=40)
        self._paint()

    @property
    def stopping(self) -> bool:
        """Cancelled, but not known to have stopped yet."""
        return self.status in ACTIVE and self.job.cancel is not None and self.job.cancel.is_set()

    @property
    def can_pause(self) -> bool:
        """Parts of a video are cut while they arrive: stopped halfway, they start over."""
        return not self.job.opts.parts

    # ---- drawing
    @staticmethod
    def _short(s: str, n: int = 90) -> str:
        return s if len(s) <= n else s[: n - 1] + "…"

    def _draw_pic(self):
        size = self.thumb_size
        self._pic_ref = card_picture(self.thumb_img, size, 6, BG, self.duration, badge=11 if size[0] > 100 else 10)
        self.pic.configure(image=self._pic_ref)

    def set_picture(self, img, duration=None):
        if img is not None:
            self.thumb_img = img
        if duration:
            self.duration = duration
        if self.built:
            self._draw_pic()

    def _refresh_meta(self):
        base = describe_finished(self.job.opts, self.detail_text, self.filepath) if self.status == "done" else ""
        base = base or (describe_options(self.job.opts) if self.raw is None else "")
        t = self._elide(" · ".join(x for x in (base, self.size) if x), 13)
        if t != self.meta.cget("text"):
            self.meta.configure(text=t)

    def fit(self, width=None):
        """Fit the title (cut with '…') and the error text to the row's real width."""
        if not self.built:
            return
        if width is None:
            width = self.master.winfo_width()
        scale = ctk.ScalingTracker.get_widget_scaling(self)
        w = int(width / scale)
        if w == getattr(self, "_fit_w", None) or w < 50:
            return  # nothing changed (or not laid out yet): doing it again could start a resize loop
        self._fit_w = w
        # a narrow window gets a smaller picture and a narrower progress column (with a margin, so a
        # scrollbar appearing can't flip it back and forth)
        # kept on the list, so a new row never gets another size than the ones already there
        was = getattr(self.master, "_narrow_rows", False)
        narrow = w < 840 if was else w < 800
        self.master._narrow_rows = narrow
        st_w = 160 if narrow else 250
        if self._st.cget("width") != st_w:
            self._st.configure(width=st_w)
            self.bar.configure(width=st_w - 20)
            if self.status == "paused":
                self.speed.configure(wraplength=st_w - 8)
        thumb = (96, 54) if narrow else (120, 68)
        if thumb != self.thumb_size:
            self.thumb_size = thumb
            self.pic.configure(width=thumb[0], height=thumb[1])
            self._draw_pic()
        # Room for the text = the row minus the other columns (their sizes are fixed in customtkinter's
        # units, so this holds at any display scale). No update_idletasks() here: fit() runs from the
        # list's <Configure>, and forcing a layout inside it would call fit() again and again.
        others = thumb[0] + st_w + 38 + 40
        room = w - others - (10 + 16 + 16 + 8 + 2 + 6) - 10
        self._room = max(80, int(room))
        if self.msg.cget("wraplength") != 0:
            self.msg.configure(wraplength=0)  # _lines() wraps it, to at most 3 lines
        self._set_title(self.job.title or self.job.url)
        self._refresh_meta()
        self._show_msg()

    def _elide(self, text, size, weight="normal"):
        scale = ctk.ScalingTracker.get_widget_scaling(self)
        f = tkfont.Font(family=FONT, size=-round(size * scale), weight=weight)
        room = getattr(self, "_room", 420) * scale
        if f.measure(text) > room:
            while text and f.measure(text + "…") > room:
                text = text[:-1]
            text = text.rstrip(" ·") + "…"
        return text

    def _set_title(self, text):
        t = self._elide(text, 15, "bold")
        if t != self.title_lbl.cget("text"):
            self.title_lbl.configure(text=t)

    def _show_status(self):
        s = self.status
        if s in ACTIVE or (s == "paused"):
            self.badge.grid_remove()
            self.prog.grid(row=1, column=0, sticky="ew")
        else:
            self.prog.grid_remove()
            words, name, color = {
                "queued": ("Queued", "clock", TEXT),
                "done": ("Finished", "check", GREEN),
                "error": ("Failed", "x", RED),
                "cancelled": ("Cancelled", "x", MUTED),
            }.get(s, (s.title(), None, TEXT))
            self.badge.configure(text="  " + words, text_color=color, image=icon(name, 22, color) if name else None)
            self.badge.grid(row=1, column=0, sticky="w")
        # The one action next to "more": pause a download, resume a paused one, open a finished one's
        # folder, retry a failed one. Everything else is in the "more" menu.
        act = {"downloading": ("pause", self._on_pause is not None) if self.can_pause else ("x", True),
               "paused": ("play", True),
               "done": ("folder", bool(self.filepath)),
               "error": ("rotate-ccw", True),
               "cancelled": ("rotate-ccw", True),
               "fetching": ("x", True),
               "processing": ("x", True)}.get(s)
        if act and act[1] and not self.stopping:
            self.act.configure(image=icon(act[0], 20 if act[0] in ("pause", "play") else 22, TEXT), state="normal")
            self.act.grid()
        else:
            self.act.grid_remove()
        self._show_msg()

    def _show_msg(self):
        """A failure says why (at most 3 lines; the whole message is in the ⋯ menu), and a finished
        playlist, a skipped file or one with a note says so."""
        s = self.status
        text, color = "", SUB
        if self.problem:
            text, color = self.problem, RED
        elif s in ("error", "cancelled") and self.detail_text and self.detail_text != "Cancelled":
            text, color = self.detail_text, RED if s == "error" else MUTED
        elif s == "paused" and self.note:
            text = self.note
        elif s == "done":
            keep = [p for p in self.detail_text.split(" · ")
                    if any(w in p for w in ("Already", "already", "unavailable", " videos"))]
            text = " · ".join(keep + ([self.note] if self.note else []))
        if text:
            want = (self._lines(text, 12, 3), color)
            if want != getattr(self, "_msg_now", None):
                self._msg_now = want
                self.msg.configure(text=want[0], text_color=color)
            self.msg.grid()
        else:
            self.msg.grid_remove()

    def _lines(self, text, size, most):
        """Word-wrap `text` to the text room and keep at most `most` lines, ending with '…' when cut."""
        scale = ctk.ScalingTracker.get_widget_scaling(self)
        f = tkfont.Font(family=FONT, size=-round(size * scale))
        room = getattr(self, "_room", 420) * scale
        lines, cur = [], ""
        for word in text.split():
            trial = f"{cur} {word}".strip()
            if f.measure(trial) <= room or not cur:
                cur = trial
            else:
                lines.append(cur)
                cur = word
        if cur:
            lines.append(cur)
        if len(lines) <= most:
            return "\n".join(lines)
        last = lines[most - 1]
        while last and f.measure(last + " …") > room:
            last = last[:-1]
        return "\n".join(lines[:most - 1] + [last.rstrip() + "…"])

    # ---- actions
    def _act(self):
        s = self.status
        if s == "downloading" and self._on_pause and self.can_pause:
            self._on_pause(self)
        elif s == "paused":
            self._on_retry(self, resume=True)
        elif s in ACTIVE:
            self._on_cancel(self)
        elif s == "done" and self.filepath:
            reveal(self.filepath)
        elif s in ("error", "cancelled"):
            self._on_retry(self)

    def _click(self):  # kept for the tests: the main action
        self._act()

    def _copy_link(self):
        self.clipboard_clear()
        self.clipboard_append(self.job.url)

    def _menu(self):
        s = self.status
        items = []
        if s == "downloading" and self._on_pause and self.can_pause and not self.stopping:
            items.append(("Pause", lambda: self._on_pause(self)))
        if s == "paused":
            items.append(("Resume", lambda: self._on_retry(self, resume=True)))
        if (s in BUSY or s == "paused") and not self.stopping:
            items.append(("Cancel download", lambda: self._on_cancel(self)))
        if s == "done" and self.filepath:
            items.append(("Show in folder", lambda: reveal(self.filepath)))
        if s in ("error", "cancelled"):
            items.append(("Try again", lambda: self._on_retry(self)))
        items.append((f"Open in {engine.site_name(self.job.url)}", lambda: webbrowser.open(self.job.url)))
        items.append(("Copy link", self._copy_link))
        if s == "error" and self.detail_text:
            items.append(("Copy error message", lambda: (self.clipboard_clear(), self.clipboard_append(self.detail_text))))
        if s not in BUSY and s != "paused" and self._on_remove:
            items += [("-",), ("Remove from list", lambda: self._on_remove(self))]
        popup(menu(self, items), self.more, align="right")

    def update_state(self, **f):
        """Take over what is new about the download. A row that isn't built yet only remembers it."""
        if "title" in f and f["title"] and not self.job.opts.title:
            self.job.title = f["title"]
            if self.built:
                self._set_title(f["title"])
        if "filepath" in f:
            self.filepath = f["filepath"]
        if "note" in f:
            self.note = f["note"] or ""
        if "size" in f and f["size"]:
            self.size = f["size"]
        if "detail" in f:
            self.detail_text = f["detail"]
        if "status" in f:
            self.status = f["status"]
            if self.status in ("done", "processing"):
                self.progress = 1.0
            if self.status in ("fetching", "queued"):
                self.progress = 0.0
        s = self.status
        if s not in ACTIVE:
            self.problem = ""
        if self.built and (f.get("size") or f.get("status") == "done"):
            self._refresh_meta()
        if "progress" in f and s in ("downloading", "paused", "done", "processing"):
            self.progress = max(0.0, min(1.0, f["progress"]))
        if s == "downloading":
            if "speed" in f or "eta" in f:
                bits = []
                if f.get("item"):
                    bits.append(f"{'Part ' if self.job.opts.parts else ''}{f['item'][0]} of {f['item'][1]}")
                bits += [f.get("speed") or "", fmt_left(f.get("eta"))]
                self.live = "  ·  ".join(b for b in bits if b)
            elif "detail" in f:
                self.live = f["detail"]
        elif s == "fetching":
            self.live = self.detail_text if "detail" in f else ""
        elif s == "processing":
            self.live = self.detail_text
        elif s == "paused":
            # YouTube's download links expire after a few hours, so a long pause may have to start over.
            self.live = "Paused downloads might not resume properly after an hour"
        if self.built:
            self._paint()

    def _paint(self):
        s = self.status
        self.bar.set(self.progress)
        if s in ACTIVE or s == "paused":
            waits = s == "paused"
            pct = f"{self.progress * 100:.0f}%"
            text = {"downloading": pct, "fetching": "Starting…", "processing": "Finishing…",
                    "paused": f"Paused  ·  {pct}"}[s]
            self.pct.configure(text="Stopping…" if self.stopping else text, text_color=SUB if waits else TEXT)
            self.speed.configure(text="" if self.stopping else self.live, font=self._f12 if waits else self._f13,
                                 text_color=AMBER if waits else SUB)
            if waits:
                self.speed.configure(wraplength=self._st.cget("width") - 8)
            self.bar.configure(progress_color="#8A6A2A" if waits else ACCENT)
        self._show_status()


# --------------------------------------------------------------------------- #
# The app's own dialog (never a Windows message box)
# --------------------------------------------------------------------------- #
def tint_titlebar(win, color: str = HEAD) -> None:
    """Paint Windows' own title bar in the app's colour (Windows 11; Windows 10 keeps its dark bar).
    The bar stays Windows' own, so moving, snapping and the window buttons work as usual."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = ctypes.windll.user32.GetParent(win.winfo_id())
        r, g, b = _hex(color)
        ref = ctypes.c_int(r | (g << 8) | (b << 16))
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 35, ctypes.byref(ref), 4)  # DWMWA_CAPTION_COLOR
        text = ctypes.c_int(0xF5F3F2)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 36, ctypes.byref(text), 4)  # DWMWA_TEXT_COLOR
    except Exception:  # noqa: BLE001 - older Windows: keep the default bar
        pass


def brand_window(win) -> None:
    """Give a pop-up window the app's icon and title bar colour. customtkinter puts its own icon on new
    windows after about 200 ms, so set ours just after that."""
    def apply():
        try:
            win.iconbitmap(ICON_PATH)
        except Exception:  # noqa: BLE001 - icon missing: keep the default
            pass
        tint_titlebar(win)
    win.after(260, apply)


class ConfirmDialog(ctk.CTkToplevel):
    """A yes/no question in the app's look. The safe choice is the default: Enter and Esc pick it."""

    def __init__(self, master, title, body, keep_text, confirm_text, on_confirm, on_keep=None):
        super().__init__(master, fg_color=CARD)
        self.title("YT Downloader")
        brand_window(self)
        self.resizable(False, False)
        self.transient(master)
        self._on_confirm, self._on_keep = on_confirm, on_keep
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
                                      text_color=ON_ACCENT, command=self.destroy)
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
            raise_window(self)
            self.grab_set()
            if not TEST_BEHIND:
                self.focus_force()
        except Exception:  # noqa: BLE001 - window already closed
            pass

    def _confirm(self):
        try:
            self.grab_release()
        except Exception:  # noqa: BLE001
            pass
        self._on_keep = None
        self.destroy()
        self._on_confirm()

    def destroy(self):
        """Closed in any other way than with the second button: the safe choice."""
        keep, self._on_keep = self._on_keep, None
        super().destroy()
        if keep is not None:
            keep()


def _px_font(widget, size: int, weight: str = "normal") -> tuple:
    """A plain Tk font tuple at the same scaled size customtkinter would use (for text-widget tags)."""
    scale = ctk.ScalingTracker.get_widget_scaling(widget)
    return (FONT, -round(size * scale), weight)


class _NotesBox(ctk.CTkTextbox):
    """A box of notes that scrolls; like a label, cget("text") gives what it says."""

    def cget(self, what):
        return self.get("1.0", "end-1c") if what == "text" else super().cget(what)


def _insert_notes(box, sections, general: bool, headings: bool) -> None:
    """What's new, as appinfo.changes_between returns it, with a heading per version when there are several."""
    tb = box._textbox
    tb.tag_configure("b", font=_px_font(box, 13, "bold"))
    tb.tag_configure("h", font=_px_font(box, 13, "bold"), foreground=MUTED, spacing1=6, spacing3=4)
    tb.tag_configure("gap", font=_px_font(box, 6))
    for v, items in sections:
        if headings:
            box.insert("end", f"Version {v}\n", "h")
        for name, text in items:
            if name:
                box.insert("end", name + ": ", "b")
            box.insert("end", text + "\n")
            box.insert("end", "\n", "gap")
    if general:
        box.insert("end", appinfo.GENERAL + "\n")


class WhatsNewDialog(ConfirmDialog):
    """A ConfirmDialog whose text is the list of changes: as tall as it needs, and scrolling when that is a lot."""

    TALLEST = 320

    def __init__(self, master, title, sections, general, headings, keep_text, confirm_text, on_confirm):
        super().__init__(master, title, "", keep_text, confirm_text, on_confirm)
        wrap = self.body.master
        self.body.destroy()
        self.body = _NotesBox(wrap, width=420, height=self.TALLEST, fg_color=CARD, text_color=TEXT, font=font(13),
                              wrap="word", border_width=0, border_spacing=0, corner_radius=0)
        self.body.pack(fill="x", pady=(10, 18), before=self.keep_btn.master)
        _insert_notes(self.body, sections, general, headings)
        tb = self.body._textbox
        while tb.get("end-2c") == "\n":  # no empty lines under the last one
            tb.delete("end-2c")
        self.body.configure(state="disabled")
        self._fit(master)

    def _fit(self, master):
        """As tall as the text, once the window has laid it out (its height depends on the real width)."""
        if not self.winfo_exists():
            return
        tb = self.body._textbox
        scale = ctk.ScalingTracker.get_widget_scaling(self.body)
        wide = self.body.winfo_width()
        if wide < 420 * scale - 2 or tb.winfo_width() < wide - 40 * scale:
            self.after(15, self._fit, master)
            return
        px = tb.count("1.0", "end", "update", "ypixels")
        px = px[0] if isinstance(px, tuple) else px
        self.body.configure(height=min(self.TALLEST, round(px / scale) + 6))
        self.update_idletasks()
        x = master.winfo_rootx() + (master.winfo_width() - self.winfo_reqwidth()) // 2
        y = master.winfo_rooty() + (master.winfo_height() - self.winfo_reqheight()) // 3
        self.geometry(f"+{max(0, x)}+{max(0, y)}")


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
                                         text_color=ON_ACCENT)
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
        # Every version since the one the user had before the last update (settings "updated_from").
        since = app.settings.get("updated_from")
        if not (appinfo.looks_like_version(since) and appinfo.is_newer(APP_VERSION, since)):
            since = None
        changelog = appinfo.read_changelog(APP_DIR)
        recent, general = appinfo.changes_between(changelog, since, APP_VERSION)
        several = bool(recent) and (len(recent) > 1 or recent[0][0] != APP_VERSION)
        ctk.CTkLabel(wn, text=f"What's new since {since}" if several else f"What's new in {APP_VERSION}",
                     font=font(15, "bold"), text_color=TEXT, anchor="w").grid(
            row=0, column=0, sticky="w", padx=18, pady=(14, 0))
        self.notes = _NotesBox(wn, fg_color=CARD, text_color=TEXT, font=font(13), wrap="word",
                               border_width=0, activate_scrollbars=True)
        self.notes.grid(row=1, column=0, sticky="nsew", padx=(10, 6), pady=(2, 10))
        _insert_notes(self.notes, recent, general, several)
        if not whats_new:
            self._earlier_notes(changelog, since or APP_VERSION)
        self.notes.configure(state="disabled")

        self.close_btn = ctk.CTkButton(self, text="Got it" if whats_new else "Close", width=110, height=34,
                                       corner_radius=10, font=font(13, "bold"), fg_color=ACCENT,
                                       hover_color=ACCENT_HOVER, text_color=ON_ACCENT, command=self.destroy)
        self.close_btn.grid(row=1, column=1, sticky="e", padx=16, pady=(12, 16))
        self.bind("<Escape>", lambda e: self.destroy())
        self.bind("<Return>", lambda e: self.destroy())

        self.refresh()
        self.update_idletasks()
        w, h = 720, 580
        x = app.winfo_rootx() + (app.winfo_width() - w) // 2
        y = app.winfo_rooty() + (app.winfo_height() - h) // 3
        self.geometry(f"{w}x{h}+{max(0, x)}+{max(0, y)}")
        self.after(150, lambda: raise_window(self))

    def _earlier_notes(self, changelog, upto):
        """About also keeps the older versions, below what's new."""
        older = []
        for v, d, items in appinfo.changelog_sections(changelog):
            kept = [(n, t) for n, t in items if not appinfo.is_general(n, t)]
            if kept and v != APP_VERSION and not appinfo.is_newer(v, upto):
                older.append((v, d, kept))
        if older:
            self.notes.insert("end", "\nEarlier versions\n", "h")
        for v, d, items in older:
            self.notes.insert("end", f"{v}" + (f"  ·  {d}" if d else "") + "\n", "b")
            for name, text in items:
                self.notes.insert("end", (f"{name}: " if name else "") + text + "\n")
            self.notes.insert("end", "\n", "gap")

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
        elif (INSTALLED and dl[0] == "failed" and upd[0] != "current" and a._update_info().get("setup_url")):
            if dl[2] == "damaged":
                text, color = f"The download of version {dl[1]} was damaged, so it wasn't used.", AMBER
            elif dl[2] == "not started":
                text, color = f"Windows couldn't start the update to version {dl[1]}. The app stays open.", RED
            else:
                text, color = f"Couldn't download version {dl[1]}. Check your internet connection.", RED
            button, notes = ("Try again", a._download_update), True
        elif upd[0] == "available":
            page = upd[2]
            if INSTALLED and a.app_release.get("setup_url") and a.app_release.get("digest"):
                text, color = f"Version {upd[1]} is out.", AMBER  # being fetched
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
                                      text_color=ON_ACCENT if needs else TEXT, text_color_disabled=MUTED)


# --------------------------------------------------------------------------- #
# Main window
# --------------------------------------------------------------------------- #
class _LookupFailed(Exception):
    pass


class _Superseded(Exception):
    pass


class StillRunning(Exception):
    """Something the engine update started can't be ended."""


class App(ctk.CTk):
    def __init__(self):
        super().__init__(fg_color=BG)
        if TEST_BEHIND:
            open_behind(self)
        ctk.set_appearance_mode("dark")
        self.title("YT Downloader")
        self._size_window()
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
        self._added, self._added_at = None, 0.0  # what was last added to the queue, see _choice
        self._want_part = None  # a link whose timeline opens as soon as it was read
        self._parts_gone = ""  # why Add to queue waits after a new read took the parts away (see PARTS_…)
        self._info_token = 0  # the lookup whose answer is on screen: only its picture goes into the preview
        self._lookup_url = None  # the link of the lookup that is running or was made for the text in the box
        self._hand_pick = None  # (resolution, format family) chosen by hand, kept when the video is read again
        self._left_top = 0  # how far the left panel is scrolled, in pixels (only in a short window)
        self._scroll_due, self._bar_from = False, (0, 0)
        self.part_on = False  # "Part of it": only self.parts of the video on screen are downloaded
        self.parts: list = []  # [[start, end], …] in seconds, in video order
        self.frames = None  # parts.Frames: the pictures on the timeline
        self._frame_at = None  # (words, seconds): the frame shown in place of the video's picture
        self._float = self._float_timer = None  # that frame above the timeline, when there's no room for it
        self._ready_shown = False
        self.versions = None  # label -> version dict, once the real list is known
        self.std_q = "1080p"
        self.last_report = None

        self._probes: dict = {}  # token -> running lookup process
        self._probe_lock = threading.Lock()
        self.active: dict = {}  # job id -> engine.JobProcess, for the downloads running now
        self._go_on: set = set()  # job ids that Quit is still stopping although the app stays open: see _carry_on
        self._closing = False
        self._stopping: list = []  # threads that end a cancelled download; Quit waits for them
        self._first: dict = {}  # job id -> such a thread, which has to be done before this job starts
        self._save_error = None  # why the list couldn't be saved the last time; None = it is saved
        self._unread: list = []  # damaged entries of queue.json that couldn't be set aside: they stay in it
        self._list_in_use = False  # queue.json couldn't be read: it isn't replaced before that has worked
        self._reopened = threading.Event()  # cleared while the app is closing: no download starts
        self._reopened.set()
        self._stopped: list = []  # (row, what it was doing, goes on after all) that Quit stopped, see _carry_on
        self._cant_ask = False  # the question about an unsaved list failed once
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

        self._restored = False
        try:
            self._list_in_use = not self._restore_queue()
        except Exception:  # noqa: BLE001 - a saved list must never stop the app from opening
            LOG.error("the saved download list broke the start; set aside as queue.json.bad:\n%s",
                      traceback.format_exc())
            for r in list(self.rows.values()):
                r.destroy()
            self.rows.clear()
            while not self.jobq.empty():
                self.jobq.get_nowait()
            self._list_in_use = not self._set_queue_aside()
            self._restored = True
            self._refresh_tabs()
        if self._list_in_use:
            self._show_saved(why_not_saved(ListInUse()))
            self._queue_save = self.after(SAVE_AGAIN * 1000, self._save_queue)  # tries to read it first
        for _ in range(PARALLEL):  # two downloads at once; the rest wait their turn
            threading.Thread(target=self._worker, daemon=True).start()
        self.after(100, self._poll)
        self.bind("<FocusIn>", self._on_focus)
        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(300, lambda: tint_titlebar(self))
        self.after(400, self._fit_left)  # once the window has its real size
        # An open menu closes on a click anywhere in the window, or when the window moves or is minimised.
        self.bind("<Button-1>", close_popup, add="+")
        self.bind("<Unmap>", lambda e: e.widget is self and close_popup(), add="+")
        self.bind("<Configure>", lambda e: e.widget is self and close_popup(), add="+")

    # -------------------------------------------------------- window size --- #
    def _work_area(self) -> tuple:
        """(left, top, width, height) in real pixels of the screen the window opens on, without the taskbar."""
        try:
            import ctypes
            from ctypes import wintypes as W

            class Info(ctypes.Structure):
                _fields_ = [("size", W.DWORD), ("monitor", W.RECT), ("work", W.RECT), ("flags", W.DWORD)]
            user32 = ctypes.WinDLL("user32")  # our own handle: its argument types bother nobody else
            user32.MonitorFromWindow.argtypes, user32.MonitorFromWindow.restype = [W.HWND, W.DWORD], W.HANDLE
            user32.GetMonitorInfoW.argtypes = [W.HANDLE, ctypes.c_void_p]
            info = Info(ctypes.sizeof(Info))
            if user32.GetMonitorInfoW(user32.MonitorFromWindow(self.winfo_id(), 2), ctypes.byref(info)):
                r = info.work
                return r.left, r.top, r.right - r.left, r.bottom - r.top
        except Exception:  # noqa: BLE001 - another system, or Windows didn't say
            pass
        return 0, 0, self.winfo_screenwidth(), self.winfo_screenheight() - 48

    def _size_window(self):
        """As large as the mockup where the screen allows it, and always wholly on the screen. The screen is
        measured in real pixels, customtkinter sizes windows in its own units (real pixels / scaling)."""
        left, top, aw, ah = self._work_area()
        s = ctk.ScalingTracker.get_window_scaling(self)
        room_w, room_h = int(aw / s) - 2, int(ah / s) - TITLE_BAR
        min_w, min_h = min(1040, room_w), min(680, room_h)  # smaller only where those don't fit
        w = max(min_w, min(1320, room_w - 40))
        h = max(min_h, min(840, room_h - 20))
        x = left + max(0, round((aw - w * s) / 2)) - round(8 * s)  # Windows counts its unseen 8 px frame
        y = top + max(0, round((ah - (h + TITLE_BAR) * s) / 2))
        self.minsize(min_w, min_h)
        self.geometry(f"{w}x{h}+{x}+{y}")

    # ---------------------------------------------------------------- UI --- #
    def _card(self, parent, **kw):
        return ctk.CTkFrame(parent, fg_color=CARD, corner_radius=14, **kw)

    def _boxed_entry(self, parent, var=None, placeholder="", icon_left=None, icon_right=None, height=42):
        """An input in a bordered box with room for icons, like the mockup's link and title fields.
        Returns (box, entry). The box turns amber while the entry has the keyboard."""
        box = ctk.CTkFrame(parent, fg_color=FIELD, border_width=1, border_color=FIELD_BORDER, corner_radius=8,
                           height=height)
        box.pack_propagate(False)
        if icon_left:
            ctk.CTkLabel(box, text="", image=icon(icon_left, 20, TEXT), width=22).pack(side="left", padx=(12, 0))
        right = None
        if icon_right:
            right = ctk.CTkLabel(box, text="", image=icon(icon_right, 18, TEXT), width=22)
            right.pack(side="right", padx=(0, 12))
        e = ctk.CTkEntry(box, textvariable=var, placeholder_text=placeholder if var is None else None,
                         font=font(14), fg_color=FIELD, border_width=0, text_color=TEXT,
                         placeholder_text_color=MUTED, height=height - 6, corner_radius=0)
        e.pack(side="left", fill="x", expand=True, padx=(6 if icon_left else 8, 4), pady=2)
        e.bind("<FocusIn>", lambda _e: box.configure(border_color=ACCENT), add="+")
        e.bind("<FocusOut>", lambda _e: box.configure(border_color=FIELD_BORDER), add="+")
        if right is not None:
            right.bind("<Button-1>", lambda _e: (e.focus_set(), e.select_range(0, "end")))
        return box, e

    def _label(self, parent, text):
        return ctk.CTkLabel(parent, text=text, font=font(14), text_color=SUB, anchor="w", height=20)

    def _build(self):
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.q_var = ctk.StringVar(value="1080p")
        self.c_var = ctk.StringVar(value=list(engine.CODECS)[0])
        self.af_var = ctk.StringVar(value="mp3")
        self.ab_var = ctk.StringVar(value="320")
        self.mode_var = ctk.StringVar(value="Video")
        self.pl_var = ctk.BooleanVar(value=False)
        self.sub_var = ctk.BooleanVar(value=False)
        # exactly what the menu ticks: none while subtitles are off
        self.sub_lang_vars = {code: ctk.BooleanVar(value=False) for code in engine.SUB_LANGS}
        self.ck_var = ctk.StringVar(value="None")
        self.best_var = ctk.BooleanVar(value=False)  # Settings: always pick the highest quality
        self.date_var = ctk.BooleanVar(value=False)  # Settings: publish date at the start of file names
        self.dir_var = ctk.StringVar(value=default_download_dir())
        self.title_var = ctk.StringVar(value="")
        self.pick = None  # the version picked from the video's real list (when known)

        # ---- Left: New download
        left = self.left = self._card(self, width=LEFT_W)
        left.grid(row=0, column=0, sticky="ns", padx=(20, 12), pady=(16, 20))
        left.pack_propagate(False)
        # The content, and under it Add to queue. In a window too short for both, the content scrolls and the
        # button stays. (Made in this order for the Tab key; the button is packed first so it keeps its room.)
        view = self.left_view = ctk.CTkFrame(left, fg_color="transparent", height=1)
        foot = self.left_foot = ctk.CTkFrame(left, fg_color="transparent")
        foot.pack(side="bottom", fill="x", padx=20, pady=(0, 20))
        view.pack(fill="both", expand=True, padx=20, pady=(16, 0))
        inner = self.left_inner = ctk.CTkFrame(view, fg_color="transparent")
        inner.place(x=0, y=0, relwidth=1)
        P = dict(fill="x")
        ctk.CTkLabel(inner, text="New download", font=font(26, "bold"), text_color=TEXT, anchor="w").pack(
            **P, pady=(0, 12))

        urlrow = ctk.CTkFrame(inner, fg_color="transparent")
        urlrow.pack(**P)
        urlrow.grid_columnconfigure(0, weight=1)
        self._last_text = ""
        self.url_box, self.url_entry = self._boxed_entry(urlrow, placeholder="Paste a YouTube or TikTok link…",
                                                         icon_left="link", height=44)
        self.url_box.grid(row=0, column=0, sticky="ew")
        ctk.CTkButton(urlrow, text="Paste", width=74, height=44, corner_radius=8, font=font(14),
                      fg_color=CARD2, hover_color=BORDER, border_width=1, border_color=FIELD_BORDER,
                      text_color=TEXT, command=self._paste).grid(row=0, column=1, padx=(10, 0))
        self.url_entry.bind("<Return>", lambda e: self._download())
        self.url_entry.bind("<Escape>", lambda e: self._clear_url())
        cb = dict(font=font(13), text_color=TEXT, fg_color=ACCENT, hover_color=ACCENT_HOVER, border_color=MUTED,
                  checkmark_color=ON_ACCENT, checkbox_width=18, checkbox_height=18)
        # Shown only when the link belongs to a playlist.
        self.pl_cb = ctk.CTkCheckBox(inner, text="Download the whole playlist", variable=self.pl_var,
                                     command=self._schedule_fetch_now, **cb)

        # Preview: the video's picture with its length, as large as the panel allows.
        self.preview_box = ctk.CTkFrame(inner, fg_color="transparent")
        self.preview_box.pack(**P, pady=(14, 0))
        self.thumb = ctk.CTkLabel(self.preview_box, text="", font=font(14), text_color=MUTED)
        self.thumb.pack()
        self._preview_img = None  # PIL picture of the current video
        self._preview_dur = None
        self._preview_size = (PREVIEW_W, round(PREVIEW_W * 9 / 16))
        self._blank_img = card_picture(None, self._preview_size, 10, CARD)
        self._old_thumbs: list = []
        self.thumb.configure(image=self._blank_img, text="Paste a link to see the video here", compound="center")
        # One line of status under the picture: looking up, ready (with the size), or why it failed.
        self.state_row = ctk.CTkFrame(inner, fg_color="transparent")
        self.state_row.grid_columnconfigure(0, weight=1)
        self.p_state = ctk.CTkLabel(self.state_row, text="", font=font(13), text_color=ACCENT, anchor="w",
                                    justify="left", wraplength=PREVIEW_W)
        self.p_state.grid(row=0, column=0, sticky="ew")
        self.retry_btn = ctk.CTkButton(self.state_row, text="Retry lookup", width=96, height=28, corner_radius=8,
                                       font=font(13), fg_color=CARD2, hover_color=BORDER, text_color=TEXT,
                                       command=self._schedule_fetch_now)
        self.retry_btn.grid(row=0, column=1, padx=(8, 0), sticky="ne")
        self.retry_btn.grid_remove()
        self._state_anchor = ctk.CTkFrame(inner, fg_color="transparent", height=0)
        self._state_anchor.pack(**P)

        self._gaps = []
        self._build_parts(inner)
        t = self._label(inner, "Title")
        t.pack(**P, pady=(10, 4))
        self._gaps.append((t, (10, 4), (4, 2)))
        self.title_box, self.title_entry = self._boxed_entry(inner, var=self.title_var, icon_right="pencil")
        self.title_box.pack(**P)
        self.title_entry.configure(state="disabled")

        modes = ctk.CTkFrame(inner, fg_color="transparent")
        modes.pack(**P, pady=(14, 0))
        self._gaps.append((modes, (14, 0), (8, 0)))
        modes.grid_columnconfigure((0, 1), weight=1, uniform="m")
        self.mode_btns = {}
        for i, (name, ico) in enumerate((("Video", "square-play"), ("Audio", "music"))):
            b = ctk.CTkButton(modes, text=name, height=42, corner_radius=8, font=font(15, "bold"),
                              border_width=1, compound="left", command=lambda n=name: self._set_mode(n))
            b.grid(row=0, column=i, sticky="ew", padx=(0, 6) if i == 0 else (6, 0))
            b._ico = ico
            self.mode_btns[name] = b
        self.mode_btn = modes  # the tour and tests point at the pair

        menus = ctk.CTkFrame(inner, fg_color="transparent")
        menus.pack(**P, pady=(14, 0))
        self._gaps.append((menus, (14, 0), (6, 0)))
        menus.grid_columnconfigure((0, 1), weight=1, uniform="q")
        self.q_lbl = self._label(menus, "Resolution")
        self.q_lbl.grid(row=0, column=0, sticky="w", pady=(0, 4))
        self.c_lbl = self._label(menus, "Format")
        self.c_lbl.grid(row=0, column=1, sticky="w", padx=(12, 0), pady=(0, 4))
        self.res_field = Field(menus, command=self._res_menu)
        self.res_field.grid(row=1, column=0, sticky="ew")
        self.fmt_field = Field(menus, command=self._fmt_menu)
        self.fmt_field.grid(row=1, column=1, sticky="ew", padx=(12, 0))
        self.q_menu = self.res_field  # older name, kept for the tour and tests

        # Subtitles above Destination; side by side while the timeline needs the room (_lay_low).
        self.low = ctk.CTkFrame(inner, fg_color="transparent")
        self.low.pack(**P)
        self.sub_lbl = self._label(self.low, "Subtitles")
        self.sub_field = Field(self.low, command=self._sub_menu, icon_name="captions", chevron="chevron-right")
        self.dir_lbl = self._label(self.low, "Destination")
        self.dir_field = Field(self.low, command=self._browse, icon_name="folder", chevron="chevron-right")
        self._lay_low()
        self.dir_var.trace_add("write", lambda *_: self._show_dir())

        self.dl_btn = ctk.CTkButton(foot, text="Add to queue", height=52, corner_radius=10, font=font(18, "bold"),
                                    fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=ON_ACCENT,
                                    image=icon("download", 24, ON_ACCENT), compound="left", command=self._download)
        self.dl_btn.pack(fill="x", pady=(18, 0))
        self._gaps.append((self.dl_btn, (18, 0), (10, 0)))
        # Shown only while the content scrolls: a line where it goes under the button, and a slim scrollbar.
        # Starts with the tight spacing, as it always has: it opens up only in a window tall enough for the full
        # picture and the wide spacing too.
        self._compact = True
        for w, _normal, tight in self._gaps:
            w.pack_configure(pady=tight)
        self._lay_low()
        self.left_line = tk.Frame(foot, height=1, bg=FIELD_BORDER, bd=0, highlightthickness=0)
        # (Our own few lines: customtkinter's scrollbar redraws with update_idletasks, which runs the fitting of
        # this panel from inside itself.)
        bar = self.left_bar = tk.Canvas(left, width=1, height=1, bg=CARD, highlightthickness=0, bd=0)
        bar.bind("<Button-1>", self._bar_press)
        bar.bind("<B1-Motion>", self._bar_drag)
        bar.bind("<Enter>", lambda e: bar.itemconfigure("thumb", fill=MUTED))
        bar.bind("<Leave>", lambda e: bar.itemconfigure("thumb", fill=FIELD_BORDER))
        self.bind_all("<MouseWheel>", self._left_wheel, add="+")
        left.bind("<Configure>", self._fit_left)
        view.bind("<Configure>", lambda e: self.after_idle(self._fit_left), add="+")
        # The content's own height only matters for scrolling: fitting the picture to it would chase its own tail.
        inner.bind("<Configure>", lambda e: self._scroll_soon(), add="+")

        # ---- Right: Downloads
        qwrap = self.qwrap = ctk.CTkFrame(self, fg_color="transparent")
        qwrap.grid(row=0, column=1, sticky="nsew", padx=(12, 20), pady=(16, 8))
        qwrap.grid_columnconfigure(0, weight=1)
        qwrap.grid_rowconfigure(3, weight=1)
        qh = ctk.CTkFrame(qwrap, fg_color="transparent")
        qh.grid(row=0, column=0, sticky="ew")
        qh.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(qh, text="Downloads", font=font(26, "bold"), text_color=TEXT, anchor="w").grid(
            row=0, column=0, sticky="w")
        self.gear = icon_button(qh, "settings", self._gear_menu, size=22, width=40, words="Settings")
        self.gear.grid(row=0, column=1, sticky="e")

        tabs = ctk.CTkFrame(qwrap, fg_color="transparent")
        tabs.grid(row=1, column=0, sticky="ew", pady=(6, 0))
        tabs.grid_columnconfigure(len(TABS), weight=1)
        self.tab = "All"
        self.tab_btns, self.tab_lines = {}, {}
        for i, name in enumerate(TABS):
            b = ctk.CTkButton(tabs, text=name, height=40, corner_radius=6, font=font(16), fg_color="transparent",
                              hover_color=CARD2, text_color=TEXT, width=96, command=lambda n=name: self._set_tab(n))
            b.grid(row=0, column=i, padx=(0 if i == 0 else 8, 0))
            line = ctk.CTkFrame(tabs, width=1, height=3, corner_radius=0, fg_color="transparent")
            line.grid(row=1, column=i, sticky="ew", padx=(0 if i == 0 else 8, 0))
            self.tab_btns[name], self.tab_lines[name] = b, line
        self.clear_btn = ctk.CTkButton(tabs, text="Clear finished", width=110, height=32, font=font(13),
                                       corner_radius=8, fg_color="transparent", hover_color=CARD2,
                                       text_color=MUTED, command=self._clear_finished)
        self.clear_btn.grid(row=0, column=len(TABS), sticky="e")
        ctk.CTkFrame(tabs, width=1, height=1, corner_radius=0, fg_color=SEP).grid(
            row=2, column=0, columnspan=len(TABS) + 1, sticky="ew")
        self.save_lbl = ctk.CTkLabel(tabs, text="", font=font(13), text_color=AMBER, anchor="w", justify="left")
        self.save_lbl.grid(row=3, column=0, columnspan=len(TABS) + 1, sticky="w", pady=(10, 2))
        self.save_lbl.grid_remove()  # shown while the list can't be saved

        self._build_tour_card(qwrap)  # row 2, shown only during the tour
        self.list = ctk.CTkScrollableFrame(qwrap, fg_color="transparent", scrollbar_button_color=CARD2,
                                           scrollbar_button_hover_color=BORDER)
        self.list.grid(row=3, column=0, sticky="nsew", pady=(8, 0))
        self.list.grid_columnconfigure(0, weight=1)
        # Rows fit the list's visible width (the canvas's, which doesn't depend on the rows themselves).
        self.list._parent_canvas.bind(
            "<Configure>", lambda e: [r.fit(e.width) for r in self._shown if r.winfo_exists()], add="+")
        # A long list is shown in pages (PAGE): buttons above the first row and below the last one.
        self._page, self._shown = 0, []
        self.pager_top, self.pager_end = self._build_pager(), self._build_pager()
        self.empty = ctk.CTkLabel(self.list, text="Nothing yet — downloads you add show up here.",
                                  font=font(14), text_color=MUTED)
        self.empty.grid(row=0, column=0, pady=48)

        # Footer: version, and the engine's status (a dot plus words; click for About and updates)
        foot = ctk.CTkFrame(qwrap, fg_color="transparent")
        foot.grid(row=4, column=0, sticky="ew", pady=(6, 0))
        foot.grid_columnconfigure(0, weight=1)
        self.foot_lbl = ctk.CTkLabel(foot, text=f"YT Downloader v{APP_VERSION}  ·  yt-dlp {yt_dlp.version.__version__}",
                                     font=font(12), text_color=MUTED, anchor="w")
        self.foot_lbl.grid(row=0, column=0, sticky="w")
        status = ctk.CTkFrame(foot, fg_color="transparent")
        status.grid(row=0, column=1, padx=(8, 0))
        self.eng_dot = ctk.CTkFrame(status, width=10, height=10, corner_radius=5, fg_color=MUTED)
        self.eng_dot.pack(side="left", padx=(0, 2))
        self.eng_btn = ctk.CTkButton(status, text="", height=30, font=font(13), corner_radius=8,
                                     fg_color="transparent", hover_color=CARD2, text_color=TEXT,
                                     command=self.open_about)
        self.eng_btn.pack(side="left")
        self.app_upd_foot = ctk.CTkButton(foot, text="", height=30, font=font(13, "bold"), corner_radius=8,
                                          fg_color="transparent", hover_color=CARD2, text_color=AMBER,
                                          command=self.open_about)  # shown only when a new app version is out
        if not engine.find_deno() and not shutil.which("node"):
            self.foot_lbl.configure(
                text="⚠ No JavaScript runtime found — YouTube quality will be limited. See Settings → Engine check.",
                text_color=AMBER)
        self._set_tab("All")

    def _lay_low(self):
        pair, tight = self.part_on, getattr(self, "_compact", False)
        pad = (6, 2) if tight else (14, 4)
        self.low.grid_columnconfigure(0, weight=4, uniform="low")  # the folder's name needs a little more
        self.low.grid_columnconfigure(1, weight=5 if pair else 0, uniform="low" if pair else "")
        for i, (lbl, field) in enumerate(((self.sub_lbl, self.sub_field), (self.dir_lbl, self.dir_field))):
            row, col, px = (0, i, (12 * i, 0)) if pair else (2 * i, 0, 0)
            lbl.grid(row=row, column=col, sticky="ew", padx=px, pady=pad)
            field.grid(row=row + 1, column=col, sticky="ew", padx=px)

    def _show_dir(self):
        path = short_path(self.dir_var.get())
        if self.part_on:  # half as wide: the folder's own name, cut with … if it has to be
            path = path.split(" / ")[-1]
            f, room = tkfont.Font(family=FONT, size=-14), 104
            if f.measure(path) > room:
                while path and f.measure(path + "…") > room:
                    path = path[:-1]
                path = path.rstrip() + "…"
        self.dir_field.set(path)

    # ------------------------------------------------- part of a video --- #
    def _build_parts(self, inner):
        """Whole video | Part of it, and below it (only for a part) the timeline and its times."""
        sw = self.part_switch = ctk.CTkFrame(inner, fg_color=FIELD, border_width=1, border_color=FIELD_BORDER,
                                             corner_radius=8)
        sw.pack(fill="x", pady=(10, 0))
        self._gaps.append((sw, (10, 0), (6, 0)))
        sw.grid_columnconfigure((0, 1), weight=1, uniform="s")
        self.part_btns = {}
        for i, (on, words) in enumerate(((False, "Whole video"), (True, "Part of it"))):
            b = ctk.CTkButton(sw, text=words, height=30, corner_radius=6, font=font(14),
                              command=lambda on=on: self._switch_part(on))
            b.grid(row=0, column=i, sticky="ew", padx=(3, 1) if i == 0 else (1, 3), pady=3)
            self.part_btns[on] = keys_too(b)

        box = self.part_box = ctk.CTkFrame(inner, fg_color="transparent")  # packed by _set_part_mode
        hold = ctk.CTkFrame(box, fg_color="transparent", height=Timeline.HEIGHT)
        hold.pack(fill="x")
        hold.pack_propagate(False)
        self.timeline = Timeline(hold, self._part_moved, self._take_times)
        self.timeline.pack(fill="both", expand=True)

        times = ctk.CTkFrame(box, fg_color="transparent")
        times.pack(fill="x", pady=(8, 0))
        self.time_vars, self.time_boxes, self.time_entries = {}, {}, {}
        for i, (which, words) in enumerate((("in", "Start"), ("out", "End"))):
            ctk.CTkLabel(times, text=words, font=font(14), text_color=SUB).pack(side="left", padx=(12 if i else 0, 6))
            var = self.time_vars[which] = ctk.StringVar()
            bx, e = self._boxed_entry(times, var=var, height=34)
            bx.configure(width=74)
            bx.pack(side="left")
            self.time_boxes[which], self.time_entries[which] = bx, e
            e.bind("<Return>", lambda _e, w=which: self._time_typed(w))
            e.bind("<FocusOut>", lambda _e, w=which: self._time_typed(w), add="+")
            e.bind("<FocusIn>", lambda _e, w=which: self.timeline.choose(w), add="+")
            e.bind("<Up>", lambda _e, w=which: self._time_step(w, 1))
            e.bind("<Down>", lambda _e, w=which: self._time_step(w, -1))
        quiet = dict(height=34, corner_radius=8, font=font(13), fg_color="transparent", hover_color=BORDER)
        self.part_add = ctk.CTkButton(times, text="+ Add a part", width=96, text_color=TEXT, border_width=1,
                                      border_color=FIELD_BORDER, command=self._part_add, **quiet)
        self.part_add.pack(side="right")
        keys_too(self.part_add)

        self.part_del = ctk.CTkButton(times, text="Remove", width=62, text_color=TEXT, border_width=1,
                                      border_color=FIELD_BORDER, command=self._part_remove, **quiet)
        keys_too(self.part_del)
        self._paint_part_switch()

    def _length(self) -> float:
        return float((self.info or {}).get("duration") or 0)

    def _parts_possible(self) -> bool:
        i = self.info
        return bool(i and not i.get("is_playlist") and not i.get("live") and self._length() >= 2 * parts_mod.MIN_PART)

    def _paint_part_switch(self):
        can = self._parts_possible()
        gone = bool(self._parts_gone)  # Part of it stays chosen, and Whole video is the way out of it
        for on, b in self.part_btns.items():
            chosen = on == (self.part_on or gone)
            b.configure(fg_color=(ACCENT if can else CARD2) if chosen else "transparent",
                        hover_color=ACCENT_HOVER if chosen else BORDER,
                        state="normal" if can or gone and not on else "disabled",
                        text_color=(ON_ACCENT if can else MUTED) if chosen else TEXT, text_color_disabled=MUTED,
                        font=font(14, "bold") if chosen and can else font(14))

    def _switch_part(self, on: bool):
        """Whole video / Part of it, chosen by hand."""
        if not on:
            self._want_part = None  # the whole video is wanted, so Add to queue needn't wait for a timeline
            if self._parts_gone:
                self._parts_gone = ""
                self._paint_part_switch()
                self._show_ready()
        self._set_part_mode(on)

    def _set_part_mode(self, on: bool):
        on = on and self._parts_possible()
        if on == self.part_on:
            return
        self.part_on = on
        if on:
            if not self.parts:
                self.parts = [[0.0, self._length()]]
                self.timeline.active, self.timeline.handle = 0, "in"
            if self.frames is None:
                got = self.frames = parts_mod.Frames(self.info, engine.fetch_thumbnail, engine.find_ffmpeg(),
                                                     lambda: self.events.put(("frames", got)))
            self.timeline.load(self._length(), self.parts, self.frames)
            self.part_box.pack(fill="x", pady=(8, 0), after=self.part_switch)
            self._paint_parts()
        else:
            self.part_box.pack_forget()
            if self.frames is not None and self.frames.reading:  # don't go on loading what nobody looks at
                self.frames.close()
                self.frames = None
            self._frame_at = None
            self._float_off()
        self._paint_part_switch()
        self._lay_low()
        self._show_dir()
        self._paint_options()
        self.update_idletasks()  # the panel's new needs, before the picture takes what is left
        self._fit_left()
        self._redraw_preview()
        self._show_ready()
        if on:
            self._reveal(self.part_box)

    def _drop_parts(self):
        """Another video (or none): back to Whole video, nothing kept."""
        if self.frames is not None:
            self.frames.close()
        self.frames = None
        self._parts_gone = ""
        self._set_part_mode(False)
        self.parts = []
        self.timeline.load(0.0, self.parts, None)
        self._paint_part_switch()

    def _part_moved(self, what: str):
        """The timeline changed a part ("in", "out", "move") or another one was chosen ("choose")."""
        if what != "choose":
            self._parts_gone = ""  # the user's own parts again
        self._paint_parts()
        a, b = self.parts[self.timeline.active]
        out = self.timeline.handle == "out"
        which = f"Part {self.timeline.active + 1} of {len(self.parts)}  ·  " if len(self.parts) > 1 else ""
        self._show_frame(which + ("End " if out else "Start ") + parts_mod.fmt_time(b if out else a),
                         b if out else a)
        self._show_ready()

    def _show_frame(self, words, sec):
        if not self.frames or not self.frames.possible:
            return  # no pictures of this video: its own picture stays, without a time that isn't its own
        self._frame_at = (words, min(sec, max(0.0, self._length() - 0.05)))
        self._redraw_preview()

    def _float_frame(self, img, words):
        """A small window has no room for the picture: then the frame floats above the timeline while a part is
        being changed, and goes away a moment later."""
        if self.preview_box.winfo_manager() and self._preview_size[1] >= 100 \
                and self._left_top <= self.preview_box.winfo_y() + self.preview_box.winfo_height() // 2:
            self._float_off()
            return
        s = ctk.ScalingTracker.get_widget_scaling(self)
        if self._float is None:
            self._float = ctk.CTkLabel(self, text="", fg_color=ACCENT, corner_radius=0)
        self._float_ref = card_picture(img, (208, 117), 0, CARD, words)
        self._float.configure(image=self._float_ref, width=212, height=121)
        t = self.timeline
        a, b = t.parts[t.active]
        x = (t.winfo_rootx() - self.winfo_rootx() + t._x(b if t.handle == "out" else a)) / s - 106
        left = (self.left.winfo_rootx() - self.winfo_rootx()) / s
        y = (self.state_row.winfo_rooty() - self.winfo_rooty()) / s - 123
        if y < 0:  # the panel is scrolled: no room above the timeline, so below its times
            y = (self.part_box.winfo_rooty() + self.part_box.winfo_height() - self.winfo_rooty()) / s + 4
        self._float.place(x=max(left + 10, min(x, left + LEFT_W - 222)), y=y)
        self._float.lift()
        if self._float_timer:
            self.after_cancel(self._float_timer)
        self._float_timer = self.after(1200, self._float_later)

    def _float_later(self):
        self._float_timer = None
        if self.timeline.dragging:
            self._float_timer = self.after(300, self._float_later)
        else:
            self._float_off()

    def _float_off(self):
        if self._float is not None:
            self._float.place_forget()

    def _paint_parts(self):
        n, i = len(self.parts), self.timeline.active
        for which, sec in zip(("in", "out"), self.parts[i]):
            self.time_vars[which].set(parts_mod.fmt_time(sec))
            self.time_boxes[which].configure(
                border_color=ACCENT if self._typing(which) else FIELD_BORDER)
        room = n < parts_mod.MAX_PARTS and self._gap()[1] - self._gap()[0] >= 2 * parts_mod.MIN_PART
        self.part_add.configure(text_color=TEXT if room else MUTED)  # pressed without room, it says why
        if (n > 1) != bool(self.part_del.winfo_manager()):  # nothing to remove from a single part
            self.part_add.configure(text="+ Add" if n > 1 else "+ Add a part", width=56 if n > 1 else 96)
            if n > 1:
                self.part_del.pack(side="right", padx=(6, 0), before=self.part_add)
            else:
                self.part_del.pack_forget()
        self.timeline.draw()

    def _typing(self, which) -> bool:
        try:
            return self.focus_get() is self.time_entries[which]._entry
        except KeyError:  # a menu or dialog of ours has the keyboard
            return False

    def _gap(self) -> tuple:
        """The widest stretch of the video that isn't in a part yet."""
        edges = [0.0] + [x for p in self.parts for x in p] + [self._length()]
        return max(zip(edges[::2], edges[1::2]), key=lambda g: g[1] - g[0])

    def _take_times(self) -> bool:
        """Buttons don't take the keyboard, so a time just typed may not have been used yet. False: it was wrong."""
        if not self.part_on:
            return True
        now = self.parts[self.timeline.active]
        typed = [(w, self.time_vars[w].get()) for w, sec in zip(("in", "out"), now)
                 if self.time_vars[w].get().strip() != parts_mod.fmt_time(sec)]
        for which, text in typed:
            self.time_vars[which].set(text)  # using the first one showed both times anew
            if not self._time_typed(which):
                return False
        return True

    def _part_add(self):
        if not self._take_times():
            return
        a, b = self._gap()
        if len(self.parts) >= parts_mod.MAX_PARTS:
            self._set_state(f"{parts_mod.MAX_PARTS} parts is the most for one video.", AMBER)
            return
        if b - a < 2 * parts_mod.MIN_PART:
            self._set_state("No room for another part yet. Make this one shorter first.", AMBER)
            return
        size = max(parts_mod.MIN_PART, min((b - a) / 3, 60.0))
        start = a + (b - a - size) / 2
        if self._length() > 300:
            start, size = round(start), max(1, round(size))
        new = [float(start), float(min(b, start + size))]
        self.parts.append(new)
        self.parts.sort()
        self.timeline.active, self.timeline.handle = self.parts.index(new), "in"
        self._part_moved("choose")

    def _part_remove(self):
        if len(self.parts) > 1:
            self.parts.pop(self.timeline.active)
            self.timeline.active = min(self.timeline.active, len(self.parts) - 1)
            self._part_moved("choose")

    def _time_step(self, which, by):
        self._time_typed(which)
        self.timeline.choose(which)
        self.timeline.nudge(by)
        return "break"

    def _time_typed(self, which):
        """A typed time moves that end of the part. A start after the end (or the other way round) moves the
        whole part there, so typing a new pair of times works in either order. False: that wasn't a time."""
        if not self.part_on:
            return True
        now = self.parts[self.timeline.active]
        old = now[which == "out"]
        text = self.time_vars[which].get()
        if text.strip() == parts_mod.fmt_time(old):
            return True
        sec = parts_mod.parse_time(text)
        if sec is None:
            self.time_vars[which].set(parts_mod.fmt_time(old))
            self._set_state("Type a time like 4:12 (minutes:seconds).", AMBER)
            return False
        lo, hi = self.timeline.limits()
        size, least = now[1] - now[0], parts_mod.MIN_PART
        if which == "in":
            past = sec >= now[1]
            now[0] = max(lo, min(sec, hi - least))
            if now[1] - now[0] < least:  # past the end: along with the whole part; just too close: the shortest part
                now[1] = min(hi, now[0] + (size if past else least))
        else:
            past = sec <= now[0]
            now[1] = min(hi, max(sec, lo + least))
            if now[1] - now[0] < least:
                if past:
                    now[0] = max(lo, now[1] - size)
                else:
                    now[1] = min(hi, now[0] + least)
                    now[0] = min(now[0], now[1] - least)
        self.timeline.handle = which
        self._part_moved(which)
        return True

    def _show_ready(self):
        """'Ready to download · about 200 MB', or what is selected and about how large that is."""
        if not self.info or self.info.get("problem") or self.info.get("is_playlist"):
            return
        if self._parts_gone:  # not "ready": Add to queue waits
            self._set_state("⚠ " + self._parts_gone, AMBER)
            self._ready_shown = True
            return
        size, dur = self._size_now(), self._length()
        about = f"  ·  about {engine.fmt_size(size)}" if size else ""
        if self.part_on and not parts_mod.is_whole(self.parts, dur):
            total, n = parts_mod.fmt_time(parts_mod.total(self.parts)), len(self.parts)
            self._set_state(f"{n} parts joined into one, {total}{about}" if n > 1 else f"{total} selected{about}",
                            GREEN)
        elif self.part_on:
            self._set_state("Whole video selected. Drag the yellow ends.", TEXT)
        else:
            self._set_state(f"Ready to download{about}", GREEN)
        self._ready_shown = True

    def _size_now(self):
        """About how large the file will be (bytes), or None."""
        dur = self._length()
        secs = parts_mod.total(self.parts) if self.part_on else dur
        if self.mode_var.get() == "Audio":
            rate = 176_400 if self.af_var.get() == "wav" else int(self.ab_var.get()) * 125
            return rate * secs if secs else None
        size = self.pick.get("size") if self.pick else None
        return size * secs / dur if size and dur and self.part_on else size

    def _fit_left(self, _event=None):
        """The left panel after anything changed size: the picture takes what room is left, and whatever
        still doesn't fit can be scrolled to."""
        self._fit_picture()
        self._scroll_soon()

    def _scroll_soon(self):
        if not self._scroll_due:  # once the new sizes are worked out
            self._scroll_due = True
            self.after_idle(self._scroll_left)

    def _left_overflow(self) -> int:
        """How many pixels of the panel's content don't fit above Add to queue."""
        height = self.left_view.winfo_height()
        return max(0, self.left_inner.winfo_reqheight() - height) if height > 1 else 0

    def _scroll_left(self, to=None):
        """Put `to` pixels of the content above the top (kept within what there is) and show the scrollbar
        only when something doesn't fit."""
        self._scroll_due = False
        over = self._left_overflow()
        to = int(max(0, min(over, self._left_top if to is None else to)))
        s = ctk.ScalingTracker.get_widget_scaling(self)
        moved, self._left_top = to != self._left_top, to
        if moved:
            self.left_inner.place(x=0, y=-to / s, relwidth=1)
        if over:
            height, total = self.left_view.winfo_height(), self.left_inner.winfo_reqheight()
            wide = max(4, round(5 * s))
            self.left_bar.place(relx=1.0, x=-round(8 * s), y=round(16 * s), anchor="ne", width=wide, height=height)
            self.left_bar.delete("thumb")
            top, end = height * to / total, height * (to + height) / total
            self.left_bar.create_line(wide / 2, top + wide / 2, wide / 2, max(top + wide / 2, end - wide / 2),
                                      width=wide, capstyle="round", fill=FIELD_BORDER, tags="thumb")
            self.left_line.place(x=0, y=0, relwidth=1)
        elif self.left_bar.winfo_manager():
            self.left_bar.place_forget()
            self.left_line.place_forget()
        if moved and self._tour_step is not None:
            self._place_ring(getattr(self, TOUR[self._tour_step][0]))

    def _bar_press(self, e):
        """A press on the thumb holds it where it is; beside it, the thumb comes to the pointer."""
        height, total = self.left_view.winfo_height(), self.left_inner.winfo_reqheight()
        if not height * self._left_top / total <= e.y <= height * (self._left_top + height) / total:
            self._scroll_left(e.y * total / height - height / 2)
        self._bar_from = (e.y_root, self._left_top)

    def _bar_drag(self, e):
        y, top = self._bar_from
        self._scroll_left(top + (e.y_root - y) * self.left_inner.winfo_reqheight() / self.left_view.winfo_height())

    def _left_wheel(self, e):
        w = e.widget
        if isinstance(w, str) or w.winfo_toplevel() is not self or not str(w).startswith(str(self.left) + ".") \
                or not self._left_overflow():
            return
        close_popup()  # it belongs to a field that is about to move
        self._scroll_left(self._left_top - e.delta / 120 * 45 * ctk.ScalingTracker.get_widget_scaling(self))

    def _in_sight(self, widget) -> tuple:
        """(top, bottom) of a widget within the panel's content, in pixels."""
        top = widget.winfo_rooty() - self.left_inner.winfo_rooty()
        return top, top + widget.winfo_height()

    def _reveal(self, widget):
        """Scroll to a part of the panel that is out of sight (the keyboard, the tour, an answer of ours)."""
        if not str(widget).startswith(str(self.left_inner) + "."):
            return
        self.update_idletasks()
        if not self._left_overflow():
            return
        top, bottom = self._in_sight(widget)
        height = self.left_view.winfo_height()
        if top < self._left_top:
            self._scroll_left(top - 8)
        elif bottom > self._left_top + height:
            self._scroll_left(min(top - 8, bottom - height + 8))

    def _fit_picture(self):
        """Shrink the preview picture when the window is short, so more of the rest stays in view.
        Room for the picture = the panel's height minus what everything else in it asks for."""
        scale = ctk.ScalingTracker.get_widget_scaling(self)
        inner = self.left_inner
        shown = self.preview_box.winfo_manager() == "pack"
        others = (inner.winfo_reqheight() + self.left_foot.winfo_reqheight()
                  - (self.preview_box.winfo_reqheight() + round(14 * scale) if shown else 0)) / scale
        room = self.left.winfo_height() / scale - 36 - others - 16 - 14  # panel padding, air, picture gap
        # The picture keeps the panel's full width and gets shorter (cropped, like the mockup) when space is
        # tight; only below a 2.6:1 strip does it get narrower too.
        full = 138  # the height at which the picture still fills the panel's width
        compact = room < full if not self._compact else room < full + COMPACT_SAVES
        if compact != self._compact:  # a short window: tighter spacing first, then a smaller picture
            self._compact = compact
            for w, normal, tight in self._gaps:
                w.pack_configure(pady=tight if compact else normal)
            self._lay_low()
            self.after_idle(self._fit_left)
            return
        # Very short (small window plus a long message under the link): no picture rather than a cut-off
        # Add to queue button. It comes back as soon as there is room.
        if room < (56 if shown else 66):
            if shown:
                self.preview_box.pack_forget()
            return
        if not shown:
            self.preview_box.pack(fill="x", pady=(14, 0),
                                  after=self.pl_cb if self.pl_cb.winfo_manager() else self.url_box.master)
        ph = int(min(round(PREVIEW_W * 9 / 16), room))
        # Choosing a part, the whole frame matters: never cropped.
        size = (min(PREVIEW_W, round(ph * (16 / 9 if self.part_on else 2.6))), ph)
        if size != self._preview_size:
            self._preview_size = size
            self._blank_img = card_picture(None, size, 10, CARD)
            self._redraw_preview()

    def _redraw_preview(self):
        img, words = self._preview_img, self._preview_dur
        if self._frame_at and self.frames is not None:
            frame = self.frames.at(self._frame_at[1], large=True)
            if frame is not None:
                img, words = engine.fit_picture(frame, (384, 216)), self._frame_at[0]
        if img is None:
            self.thumb.configure(image=self._blank_img)
            return
        if self._thumb_ref is not None:
            self._old_thumbs = (self._old_thumbs + [self._thumb_ref])[-3:]
        self._thumb_ref = card_picture(img, self._preview_size, 10, CARD, words)
        if self._frame_at and words == self._frame_at[0]:
            self._float_frame(img, words)
        self.thumb.configure(image=self._thumb_ref, text="")

    # ------------------------------------------------------ menus & tabs --- #
    def _gear_menu(self):
        signin = [(name.title() if name != "None" else "Not signed in", self.ck_var, name, self._signin_changed)
                  for name in engine.COOKIE_BROWSERS]
        popup(menu(self, [
            ("Open download folder", self._open_dir),
            ("Versions and engine check…", self._open_details),
            ("-",),
            ("#", "For new downloads"),
            ("Always pick the highest quality", self.best_var, self._best_changed),
            ("Put the publish date in file names", self.date_var, self._persist),
            ("-",),
            ("#", "Sign in through your browser"),
            *signin,
            ("-",),
            ("Take the tour again", self.start_tour),
            ("About and updates…", self.open_about),
        ]), self.gear, align="right", width=240)

    def _best_changed(self):
        """Highest quality on: Resolution starts at the best the video has ("Best available" before a
        lookup). Off: back to the usual 1080p. The video on screen is picked again straight away."""
        self.std_q = "Best available" if self.best_var.get() else "1080p"
        self.q_var.set(self.std_q)
        an = (self.info or {}).get("analysis")
        if self.versions is not None and an and an.get("versions"):
            self._apply_versions(an["versions"])
        self._paint_options()
        self._persist()

    def _signin_changed(self):
        # A different sign-in can unlock more versions, so look the video up again.
        self._persist()
        if self._url_text().strip():
            self._schedule_fetch_now()

    def _set_mode(self, name):
        self.mode_var.set(name)
        self._mode_changed()

    def _paint_modes(self):
        for name, b in self.mode_btns.items():
            on = self.mode_var.get() == name
            b.configure(fg_color=ACCENT if on else CARD2, hover_color=ACCENT_HOVER if on else BORDER,
                        text_color=ON_ACCENT if on else TEXT, border_color=ACCENT if on else FIELD_BORDER,
                        image=icon(b._ico, 22, ON_ACCENT if on else TEXT))

    def _res_menu(self):
        if self.mode_var.get() == "Audio":
            items = [(f.upper(), self.af_var, f, lambda: self._set_var(self.af_var, self.af_var.get()))
                     for f in engine.AUDIO_FORMATS]
        elif self.versions:
            cur = self.pick and res_key(self.pick)
            items = [(k, lambda k=k: self._pick_res(k), "selected") if k == cur else (k, lambda k=k: self._pick_res(k))
                     for k in self.versions]
        else:
            items = [(q, self.q_var, q, lambda: self._set_var(self.q_var, self.q_var.get())) for q in engine.QUALITIES]
        popup(menu(self, items), self.res_field, width=self._field_w(self.res_field))

    def _fmt_menu(self):
        if self.mode_var.get() == "Audio":
            items = [(f"{b} kbps", self.ab_var, b, lambda: self._set_var(self.ab_var, self.ab_var.get()))
                     for b in engine.AUDIO_BITRATES]
        elif self.versions:
            res = self.pick and res_key(self.pick)
            items = []
            for v in self.versions.get(res, []):
                text = fmt_name(v) + (f"  ·  ~{engine.fmt_size(v['size'])}" if v.get("size") else "")
                items.append((text, lambda v=v: self._pick_version(v)) + (("selected",) if v is self.pick else ()))
        else:
            items = [(CODEC_NAMES.get(c, c), self.c_var, c, lambda: self._set_var(self.c_var, self.c_var.get()))
                     for c in engine.CODECS]
        popup(menu(self, items), self.fmt_field, width=self._field_w(self.fmt_field))

    def _sub_menu(self):
        off = ("No subtitles", lambda: self._set_subs(False))
        items = [off + (("selected",) if not self.sub_var.get() else ()), ("-",), ("#", "Languages (tick several)")]
        items += [(name, self.sub_lang_vars[code], lambda: self._set_subs(True))
                  for code, name in engine.SUB_LANGS.items()]
        popup(menu(self, items), self.sub_field, width=self._field_w(self.sub_field))

    def _field_w(self, field) -> int:
        """A dropdown is as wide as the box it opens from (in customtkinter's units)."""
        return int(field.winfo_width() / ctk.ScalingTracker.get_widget_scaling(self)) - 12

    def _set_subs(self, on):
        if on and not any(v.get() for v in self.sub_lang_vars.values()):
            on = False
        if not on:  # off shows no language ticked, so the next one clicked is the one switched on
            for v in self.sub_lang_vars.values():
                v.set(False)
        self.sub_var.set(on)
        self._paint_options()
        self._persist()

    def _sub_langs(self) -> list:
        return [c for c, v in self.sub_lang_vars.items() if v.get()]

    def _set_var(self, var, value):
        var.set(value)
        if var is self.q_var:
            self.std_q = value
            self.best_var.set(value == "Best available")
        self._paint_options()
        if self._ready_shown:
            self._show_ready()
        self._persist()

    def _pick_res(self, key):
        """A resolution from the video's list: keep the format family if that resolution has it."""
        options = self.versions.get(key) or []
        fam = self.pick["family"] if self.pick else None
        same = [v for v in options if v["family"] == fam]
        self._pick_version((same or options)[0])

    def _pick_version(self, v, by_hand=True):
        self.pick = v
        self._hand_pick = (res_key(v), v["family"]) if by_hand else None
        self._paint_options()
        self._show_ready()

    def _paint_options(self):
        """Show the current choices in the four fields (they depend on Video/Audio and on the lookup)."""
        audio = self.mode_var.get() == "Audio"
        self.q_lbl.configure(text="Format" if audio else "Resolution")
        self.c_lbl.configure(text="Bitrate" if audio else "Format")
        if audio:
            self.res_field.set(self.af_var.get().upper())
            wav = self.af_var.get() == "wav"
            self.fmt_field.set("Lossless" if wav else f"{self.ab_var.get()} kbps")
            self.fmt_field.set_enabled(not wav)
        elif self.versions and self.pick:
            self.res_field.set(res_key(self.pick))
            self.fmt_field.set(fmt_name(self.pick))
            if self.part_on:  # an exact cut is made anew, always in the same format
                self.fmt_field.set("MP4 · H.265" if self.pick.get("hdr") else "MP4 · H.264")
            self.fmt_field.set_enabled(not self.part_on and len(self.versions.get(res_key(self.pick), [])) > 1)
        else:
            self.res_field.set(self.q_var.get())
            self.fmt_field.set(CODEC_NAMES.get(self.c_var.get(), self.c_var.get()))
            self.fmt_field.set_enabled(True)
        langs = self._sub_langs()
        if audio:
            self.sub_field.set("Not for audio")
        elif not self.sub_var.get() or not langs:
            self.sub_field.set("Off")
        else:
            names = [engine.SUB_LANGS[c] for c in langs]
            self.sub_field.set(" + ".join(names) if len(names) <= 2 else f"{names[0]} + {len(names) - 1} more")
        self.sub_field.set_enabled(not audio)

    def _build_pager(self) -> dict:
        box = ctk.CTkFrame(self.list, fg_color="transparent")
        look = dict(height=34, corner_radius=10, font=font(13), fg_color=CARD2, hover_color=BORDER, text_color=TEXT)
        newer = ctk.CTkButton(box, text="Show newer downloads", width=170, command=lambda: self._turn_page(-1), **look)
        older = ctk.CTkButton(box, text="Show older downloads", width=170, command=lambda: self._turn_page(1), **look)
        where = ctk.CTkLabel(box, text="", font=font(13), text_color=MUTED)
        for i, w in enumerate((newer, older, where)):
            w.grid(row=0, column=i, padx=(0, 12))
        return {"box": box, "newer": newer, "older": older, "where": where}

    def _turn_page(self, by):
        self._page += by
        self._refresh_tabs()
        self.list._parent_canvas.yview_moveto(0)

    def _paint_pager(self, total):
        first, more = self._page * PAGE, (self._page + 1) * PAGE < total
        for pager, place, older in ((self.pager_top, 1, False), (self.pager_end, PAGE + 2, more)):
            if total <= PAGE or (pager is self.pager_top and not first):
                pager["box"].grid_remove()
                continue
            pager["newer"].grid() if first else pager["newer"].grid_remove()
            pager["older"].grid() if older else pager["older"].grid_remove()
            pager["where"].configure(text=f"{first + 1} to {min(total, first + PAGE)} of {total}")
            pager["box"].grid(row=place, column=0, sticky="w", padx=10, pady=14)

    def _set_tab(self, name):
        self.tab = name
        for n, b in self.tab_btns.items():
            on = n == name
            b.configure(text_color=ACCENT if on else TEXT, font=font(16, "bold") if on else font(16))
            self.tab_lines[n].configure(fg_color=ACCENT if on else "transparent")
        if self._page:
            self._page = 0
            self.list._parent_canvas.yview_moveto(0)
        self._refresh_tabs()

    def _refresh_tabs(self):
        """Counts on the tabs, and only the rows the chosen tab is about, a page of them. Also saves the list soon."""
        self._queue_changed()
        counts = {n: sum(1 for r in self.rows.values() if s is None or r.status in s) for n, s in TABS.items()}
        for n, b in self.tab_btns.items():
            text = f"{n} {counts[n]}" if counts[n] else n
            if b.cget("text") != text:
                b.configure(text=text)
        if counts["Finished"]:
            self.clear_btn.grid()
        else:  # nothing to clear
            self.clear_btn.grid_remove()
        want, total = TABS[self.tab], counts[self.tab]
        here = sorted((r for r in self.rows.values() if want is None or r.status in want), key=lambda r: r.order)
        self._page = min(self._page, max(0, total - 1) // PAGE)
        here = here[self._page * PAGE:(self._page + 1) * PAGE]
        for r in self._shown:
            if r not in here and r.winfo_exists():
                r.hide()
        self._shown = here
        width = self.list._parent_canvas.winfo_width()
        for i, r in enumerate(here):
            r.show(i + 2, width)
        self._paint_pager(total)
        if self._tour_step is not None and not self.rows:
            return
        if total:
            self.empty.grid_remove()
        else:
            self.empty.configure(text="Nothing yet — downloads you add show up here." if self.tab == "All"
                                 else f"Nothing {self.tab.lower()} right now.")
            self.empty.grid()

    # ---------------------------------------------------------- settings --- #
    def _load_settings_into_ui(self):
        s = self.settings
        self.dir_var.set(s.get("out_dir") or default_download_dir())
        if s.get("mode") in ("Video", "Audio"):
            self.mode_var.set(s["mode"])
        if s.get("quality") in engine.QUALITIES:
            self.q_var.set(s["quality"])
            self.std_q = s["quality"]
        self.best_var.set(self.std_q == "Best available")
        self.date_var.set(bool(s.get("date_in_name", False)))
        if s.get("codec") in engine.CODECS:
            self.c_var.set(s["codec"])
        if s.get("audio_format") in engine.AUDIO_FORMATS:
            self.af_var.set(s["audio_format"])
        if s.get("audio_bitrate") in engine.AUDIO_BITRATES:
            self.ab_var.set(s["audio_bitrate"])
        self.pl_var.set(bool(s.get("playlist", False)))
        on = bool(s.get("subtitles", False))
        langs = [c for c in s.get("sub_langs") or [] if c in engine.SUB_LANGS] or ["en", "ar"]
        self.sub_var.set(on)
        for c, v in self.sub_lang_vars.items():
            v.set(on and c in langs)
        if s.get("cookies") in engine.COOKIE_BROWSERS:
            self.ck_var.set(s["cookies"])
        self._show_dir()
        self._mode_changed()

    def _collect_options(self, use_versions: bool = False) -> Options:
        o = self._collect_base()
        if use_versions and self.versions and self.pick and o.mode == "video":
            v = self.pick
            o.format_id = engine.format_selector(v)
            o.merge = v.get("merge")
            o.height = v.get("height")
            o.family = v.get("family")
            o.fps, o.hdr = int(v.get("fps") or 0), bool(v.get("hdr"))
        return o

    def _collect_base(self) -> Options:
        return Options(
            out_dir=self.dir_var.get().strip() or default_download_dir(),
            mode="audio" if self.mode_var.get() == "Audio" else "video",
            quality=self.std_q if self.versions is not None else self.q_var.get(),
            codec=self.c_var.get(),
            audio_format=self.af_var.get(),
            audio_bitrate=self.ab_var.get(),
            playlist=PLAYLISTS and bool(self.pl_var.get()),
            subtitles=bool(self.sub_var.get()) and bool(self._sub_langs()),
            sub_langs=self._sub_langs() or ["en"],
            cookies=self.ck_var.get(),
            date_in_name=bool(self.date_var.get()),
        )

    def _persist(self):
        o = self._collect_options()
        save_settings({
            "out_dir": o.out_dir, "mode": self.mode_var.get(), "quality": o.quality, "codec": o.codec,
            "audio_format": o.audio_format, "audio_bitrate": o.audio_bitrate, "playlist": o.playlist,
            "subtitles": bool(self.sub_var.get()), "sub_langs": self._sub_langs(), "cookies": o.cookies,
            "date_in_name": o.date_in_name,
            **{k: self.settings[k] for k in ("tour_seen", "last_version_seen", "updated_from") if k in self.settings},
        })

    def _busy_rows(self) -> list:
        return [r for r in self.rows.values() if r.status in BUSY and not r.job.cancel.is_set()]

    def _paused_rows(self) -> list:
        return [r for r in self.rows.values() if r.status == "paused"]

    def _asking(self) -> bool:
        dlg = getattr(self, "_quit_dialog", None)
        return dlg is not None and bool(dlg.winfo_exists())

    def _on_close(self):
        if self._asking():
            raise_window(self._quit_dialog)
            return
        if self._closing:
            return
        try:
            self._ask_to_quit()
        except Exception:  # noqa: BLE001 - the window can always be closed
            LOG.error("asking before Quit failed:\n%s", traceback.format_exc())
            self._quit_now()

    def _ask_to_quit(self):
        running = [r for r in self._busy_rows() if r.status != "queued"]
        if running:
            self._quit_dialog = ConfirmDialog(self, "Quit while downloading?", self._quit_warning(running),
                                              "Keep downloading", "Quit", on_confirm=self._quit_now)
            return
        self._quit_now()

    @staticmethod
    def _quit_warning(running) -> str:
        """What Quit really does to the downloads running now (see _stop_everything)."""
        n = len(running)
        again = sum(1 for r in running if r.status == "processing" or not r.can_pause)  # these start over
        paused, body = n - again, f"{n} download{'s are' if n > 1 else ' is'} still running. "
        if all(r.can_pause and r.status == "processing" for r in running):
            body += f"{'They are' if n > 1 else 'It is'} just being finished. "
        if paused:
            who = f"{paused} {'are' if paused > 1 else 'is'}" if again else "they are" if n > 1 else "it is"
            body += f"If you quit now, {who} paused, and you can resume when you open YT Downloader again. "
            if again:
                body += f"The other {f'{again} start' if again > 1 else 'one starts'} again from the beginning. "
        else:
            body += (f"If you quit now, {'they start' if n > 1 else 'it starts'} again from the beginning when you open "
                     "YT Downloader again. ")
        return body + "Your list and the downloads waiting in it are kept."

    def _quit_now(self, then=None):
        """Stop the downloads, save the list, run `then`, end. Running downloads are paused (their unfinished files
        kept for next time); one that was merging or converting is stopped, cleaned up and waits in the queue to start
        again. `then` (the start of an update's installer) runs only once the list is safe, and returns True when it
        has started it: otherwise the app stays open. Whatever else goes wrong on the way, Quit ends the app."""
        self._reopened.clear()
        self._closing = True
        try:
            self._stop_everything()
        except Exception:  # noqa: BLE001 - nothing may stop Quit, least of all before the list is saved
            LOG.error("quitting: stopping the downloads failed:\n%s", traceback.format_exc())
        self.leave_when_saved(then)

    def leave_when_saved(self, then=None):
        """The one place that decides whether the app may end: when everything has stopped (_quit_now) and the list, as
        it is then, was saved. Otherwise it asks, and goes on with the downloads if the app is to stay open."""
        try:
            if self._save_queue():
                self._end(then)
                return
            why = f" ({self._save_error})" if self._save_error else ""
            body = (f"Your Downloads list can't be saved right now{why}. If you leave now, the newest changes are "
                    "lost: downloads you just added are gone, and finished ones may start again next time.")
            if self._stopped:
                body += " If you keep the app open, your downloads go on."
            for row, *_ in self._stopped:
                self._show_row(row, status=row.status)
            self._quit_dialog = ConfirmDialog(
                self, "Your list isn't saved", body, "Keep it open",
                "Quit anyway" if then is None else "Update anyway",
                on_confirm=lambda: self._end(then), on_keep=self._carry_on)
        except Exception:  # noqa: BLE001 - never closes with an unsaved list nobody was asked about ...
            LOG.error("asking about the unsaved list failed:\n%s", traceback.format_exc())
            if self._cant_ask and then is None:  # ... but a second Quit does: the window can always be closed
                self._end()
            else:
                self._cant_ask = True
                self._carry_on()

    def _carry_on(self):
        """The app stays open after all: what was stopped for Quit goes on. How each download ended is told by its own
        last report, not guessed: one that is still stopping is shown as running until that report comes."""
        stopped, self._stopped = self._stopped, []
        self._closing = False
        self._reopened.set()
        stopping = []
        for row, was, goes_on in stopped:
            if row.job.id in self.active:
                stopping.append(row)
                if goes_on:
                    self._go_on.add(row.job.id)
                    self._show_row(row, status=was)
                else:
                    self._did_not_stop(row, was)
        try:
            self._poll_once()  # the last reports of the others
        except Exception:  # noqa: BLE001
            LOG.error("last events failed:\n%s", traceback.format_exc())
        for row, _was, goes_on in stopped:
            if goes_on and row not in stopping:
                self._start_again(row)
        self._refresh_tabs()

    def _start_again(self, row: Row):
        """After its last report: a download that only Quit had stopped."""
        self._go_on.discard(row.job.id)
        if self.rows.get(row.job.id) is row and not row.job.cancel.is_set() \
                and row.status in ("paused", "queued", "cancelled"):
            self._retry_row(row, resume=True)

    @staticmethod
    def _show_row(row: Row, **fields):
        """A new state counts even if the row can't be drawn."""
        try:
            row.update_state(**fields)
        except Exception:  # noqa: BLE001
            LOG.error("a row can't be drawn:\n%s", traceback.format_exc())

    def _end(self, then=None):
        if then is not None:
            try:
                stay = then() is not True
            except Exception:  # noqa: BLE001 - said by whoever wrote `then`; the app is still here
                LOG.error("starting the update failed:\n%s", traceback.format_exc())
                stay = True
            if stay:
                self._carry_on()
                return
        try:
            for step in (self._end_lookups, self._persist, self.destroy):
                try:
                    step()
                except Exception:  # noqa: BLE001
                    LOG.error("quitting: %s failed:\n%s", getattr(step, "__name__", step), traceback.format_exc())
        finally:
            os._exit(0)  # the worker threads are stopped; don't wait for them

    def _end_lookups(self):
        ends = [threading.Thread(target=self._kill_probes, kwargs={"wait": True}, daemon=True)]
        if self.frames is not None:
            ends.append(threading.Thread(target=self.frames.close, daemon=True))
        for t in ends:
            t.start()
        for t in ends:
            t.join(3)

    def _stop_everything(self):
        """Stop all downloads at the same time, and wait for them at most QUIT_WAIT seconds together."""
        end = time.monotonic() + QUIT_WAIT
        try:
            self._poll_once()  # what the downloads reported in the last moment, "done" above all
        except Exception:  # noqa: BLE001
            LOG.error("last events failed:\n%s", traceback.format_exc())
        going_on, self._go_on = self._go_on, set()
        self._stopped, plan, waits = [], [], list(self._stopping)
        for jid, proc in list(self.active.items()):
            row = self.rows.get(jid)
            if row is None or row.job.cancel.is_set():
                after, pause = "cancelled", False  # a moment ago: it stays cancelled
            elif row.status == "processing" or not row.can_pause:
                after, pause = "queued", False  # starts again
            else:
                after, pause = "queued" if row.status in ("fetching", "queued") else "paused", True
            if row is not None:
                plan.append((row, proc, after))
                self._stopped.append((row, "fetching" if row.status == "queued" else row.status,
                                      after != "cancelled" and (jid in going_on or not proc.paused)))  # not by hand
            waits.append(threading.Thread(target=proc.stop, kwargs={"pause": pause}, daemon=True))
            waits[-1].start()
        for t in waits:
            t.join(max(0, end - time.monotonic()))
        while self.active and time.monotonic() < end:  # their threads hear how it ended, and remove the files
            time.sleep(0.02)
        others = []
        while True:  # the last reports count, also of a download that had just stopped by itself
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            if ev[0] != "job":
                others.append(ev)
            elif ev[1] in self.rows and (ev[2].get("status") in ("done", "error") or (
                    ev[2].get("status") in ("paused", "cancelled") and self.rows[ev[1]].status in BUSY)):
                self._last_report(self.rows[ev[1]], ev[2])
        for ev in others:  # in case the app stays open
            self.events.put(ev)
        for row, proc, after in plan:
            if row.job.id in self.active:
                LOG.warning("quit: job #%d didn't stop within %d s; its files are kept", row.job.id, QUIT_WAIT)
            if getattr(proc, "finished", None):  # completed in its last moment: not again next time
                self._last_report(row, proc.finished)
            elif row.status not in ("done", "error"):
                row.status = after
            LOG.info("quit during job #%d: %s", row.job.id, row.status)
        for row in self.rows.values():
            if row.job.cancel.is_set() and row.status in (*BUSY, "cancelled"):
                row.status, row.detail_text = "cancelled", "Cancelled"

    def _last_report(self, row: Row, said: dict):
        self._show_row(row, **{k: v for k, v in said.items()
                               if k in ("status", "progress", "detail", "filepath", "size", "note")})

    # ------------------------------------------------------------ events --- #
    def _mode_changed(self):
        self._paint_modes()
        self._paint_options()
        if self._ready_shown:
            self._show_ready()  # sound is smaller

    def _url_text(self) -> str:
        return self.url_entry.get()

    def _set_url_text(self, text: str) -> None:
        self.url_entry.delete(0, "end")
        if text:
            self.url_entry.insert(0, text)
        self._show_playlist_choice()

    def _show_playlist_choice(self):
        url = engine.extract_url(self._url_text()) or ""
        if PLAYLISTS and "list=" in url:
            self.pl_cb.pack(fill="x", pady=(10, 0), after=self.url_box.master)
        else:
            self.pl_cb.pack_forget()

    def _on_focus(self, event):
        # Auto-fill the box if a YouTube or TikTok link is waiting on the clipboard. A video that was added to the
        # queue makes way for it, unless something was changed since: then it is being prepared for another download.
        if isinstance(event.widget, tk.Misc) and event.widget is not self:
            self._reveal(event.widget)  # reached with Tab in a scrolled panel
        if event.widget is not self or self._url_text().strip() and self._added != self._choice():
            return
        try:
            clip = self.clipboard_get()
        except Exception:
            return
        url = engine.extract_url(clip)
        if url and engine.is_supported(url) and url != self._last_clip:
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
            self._set_state("The clipboard is empty.", MUTED)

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
            self._set_state(f"Can't open that folder: {e.strerror or e}. Choose another under Destination.", RED)
            return
        reveal(d)

    def _set_state(self, text, color=ACCENT):
        self._ready_shown = False
        lines = self.p_state.winfo_reqheight() if self.state_row.winfo_manager() else 0
        self.p_state.configure(text=text, text_color=color)
        if text:
            self.state_row.pack(fill="x", pady=(8, 0), before=self._state_anchor)
        else:
            self.state_row.pack_forget()
        if lines != (self.p_state.winfo_reqheight() if text else 0):
            self.update_idletasks()  # the line came, went or got longer: the picture gives way
            self._fit_left()

    # ----------------------------------------------------------- preview --- #
    def _schedule_fetch(self):
        """The text in the box changed (typed, pasted with the keyboard, picked up from the clipboard)."""
        url = engine.extract_url(self._url_text())
        if url and url == self._lookup_url:
            return  # the same link with something else around it: its lookup stands
        self._lookup_url = None
        self.fetch_token += 1  # an answer for the earlier text is never shown for this one
        if self._debounce:
            self.after_cancel(self._debounce)
        self._debounce = self.after(550, self._start_fetch)

    def _schedule_fetch_now(self):
        self._last_text = self._url_text()  # one lookup: the next look at the box must not start another
        self.fetch_token += 1  # an answer still on its way belongs to what was there before
        if self._debounce:
            self.after_cancel(self._debounce)
        self._debounce = self.after(10, self._start_fetch)

    def _apply_versions(self, versions):
        """The video's real versions replace the generic choices: Resolution lists what it offers."""
        if self.versions is None:
            self.std_q = self.q_var.get() if self.q_var.get() in engine.QUALITIES else self.std_q
        self.versions = group_versions(versions)
        cap = engine.QUALITIES.get(self.std_q)
        h264 = engine.CODECS.get(self.c_var.get()) == "h264"
        fits = [k for k, vs in self.versions.items() if not cap or vs[0]["height"] <= cap]
        if not fits:  # nothing that small: the smallest there is, not the largest
            low = min(vs[0]["height"] for vs in self.versions.values())
            fits = [k for k, vs in self.versions.items() if vs[0]["height"] == low]
        sdr = [k for k in fits if not self.versions[k][0]["hdr"]] or fits
        opts = self.versions[sdr[0]]
        pick = next((v for v in opts if h264 and v["family"] == "H.264"), opts[0])
        self._pick_version(pick, by_hand=False)

    def _restore_menu(self):
        if self.versions is None:
            return
        self.versions = None
        self.pick = None
        self.q_var.set(self.std_q if self.std_q in engine.QUALITIES else "1080p")
        self._paint_options()

    def _reset_preview(self, msg="Paste a link to see the video here"):
        self.retry_btn.grid_remove()
        self._restore_menu()
        self._hand_pick = None
        self.last_report = None
        self._drop_parts()
        self.info = None
        self.info_url = None
        self._paint_part_switch()
        self.title_var.set("")
        self.title_entry.configure(state="disabled")
        self._set_state("")
        if self._thumb_ref is not None:
            self._old_thumbs = (self._old_thumbs + [self._thumb_ref])[-3:]  # keep alive a little longer
        self._thumb_ref = None
        self._preview_img, self._preview_dur = None, None
        try:
            self.thumb.configure(image=self._blank_img, text=msg)
        except Exception:  # noqa: BLE001 - the preview box must never block a lookup
            LOG.error("thumbnail reset failed:\n%s", traceback.format_exc())

    def _start_fetch(self):
        if self._debounce:  # called straight (a held lookup let go) while a timer still waits: one lookup
            self.after_cancel(self._debounce)
        self._debounce = None
        self.fetch_token += 1  # first, so an older lookup that is only just starting gives up by itself
        self._kill_probes()
        url = self._lookup_url = engine.extract_url(self._url_text())
        if not url:  # nothing, or not a link: the video that was shown goes
            self.fetch_token += 1
            self._want_part = None
            self._reset_preview()
            return
        problem = self._link_problem(url)
        if problem:
            self.fetch_token += 1
            self._want_part = None
            self._reset_preview()
            self._set_state("⚠ " + problem, AMBER)
            return
        if not self.engine_free.is_set():  # being updated: looked up when that's done
            return self._hold_lookup()
        self.fetch_token += 1
        token = self.fetch_token
        try:
            if self.info is not None and self.info_url == url:
                # The video on screen is read again (another sign-in, pasted again): it stays, with its choices.
                self.retry_btn.grid_remove()
                if self.part_on:  # Add to queue waits, so the parts can't turn into the whole video
                    self._want_part = url
                self._set_state(READ_AGAIN if self.part_on else "Reading the video again…", ACCENT)
            else:
                self._reset_preview("Looking up video…")
                self._set_state(READ_FIRST if self._want_part == url else "Fetching details…", ACCENT)
        except Exception:  # noqa: BLE001 - always start the lookup, even if the preview misbehaves
            LOG.error("preview reset failed:\n%s", traceback.format_exc())
        playlist, cookies = PLAYLISTS and bool(self.pl_var.get()), self.ck_var.get()

        def work():
            t0 = time.time()
            LOG.info("lookup #%d start: %s", token, url)
            try:
                info = self._probe(token, url, playlist, cookies)
                for w in info.get("warnings") or []:
                    LOG.warning("lookup #%d yt-dlp: %s", token, w)
                LOG.info("lookup #%d ok in %.1fs: %s (max %sp)", token, time.time() - t0, info.get("title"),
                         (info.get("analysis") or {}).get("max_height"))
                # Title and versions at once; the picture follows, so a slow one holds nothing up.
                self.events.put(("info", token, url, info, None))
                if info.get("thumbnail"):
                    img = None
                    try:
                        img = engine.prepare_thumbnail(engine.fetch_thumbnail(info["thumbnail"]), size=(384, 216))
                    except Exception as e:  # noqa: BLE001 - the preview is optional
                        LOG.info("lookup #%d: no preview picture (%s)", token, e)
                    self.events.put(("info_pic", token, url, img))
            except _Superseded:
                LOG.info("lookup #%d superseded by a newer one", token)
            except Exception as e:  # noqa: BLE001
                msg = e.args[0] if isinstance(e, _LookupFailed) else engine.friendly_error(e)
                LOG.error("lookup #%d failed after %.1fs: %s", token, time.time() - t0, msg)
                self.events.put(("info_err", token, url, msg))

        threading.Thread(target=work, daemon=True).start()

    @staticmethod
    def _link_problem(url) -> Optional[str]:
        """Links turned away before any lookup: a whole playlist (switched off), a TikTok profile or photo."""
        if not PLAYLISTS and engine.is_playlist_link(url):
            return NO_PLAYLISTS
        return engine.link_problem(url)

    def _probe(self, token, url, playlist, cookies) -> dict:
        """Run the lookup in its own process so it can never be blocked by a running download, and can be killed."""
        fd, out = tempfile.mkstemp(prefix="ytdl_probe_", suffix=".json")
        os.close(fd)
        args = ["--probe", url, "1" if playlist else "0", cookies or "None", out]
        try:
            # Start and register under one lock, so a newer lookup (or quitting) can't miss this one.
            with self._probe_lock:
                if token != self.fetch_token or self._closing:
                    raise _Superseded()
                if not self.engine_free.is_set():  # the update began a moment ago: looked up when it's done
                    self._held_lookup = True
                    raise _Superseded()
                proc = engine.start_helper(args, stdout=subprocess.DEVNULL)
                self._probes[token] = proc
            try:
                proc.wait(timeout=LOOKUP_TIMEOUT)
            except subprocess.TimeoutExpired:
                engine.kill_tree(proc)
                raise _LookupFailed(f"Lookup timed out after {LOOKUP_TIMEOUT} s — the site didn't answer. "
                                    "Press “Retry lookup”, or press Add to queue anyway (uses the Resolution menu).")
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

    def _kill_probes(self, wait=False):
        """Stop the running lookups and what they started (deno). In the background, because it takes a
        moment and this runs on the window's thread; wait=True when quitting."""
        with self._probe_lock:
            procs = list(self._probes.values())
        for proc in procs:
            t = threading.Thread(target=engine.kill_tree, args=(proc,), daemon=True)
            t.start()
            if wait:
                t.join(5)

    def _tk_error(self, exc, val, tb):
        LOG.error("UI error:\n%s", "".join(traceback.format_exception(exc, val, tb)))

    def _show_info(self, url, info, img):
        kept = self._kept_choices(url)
        if kept and img is None:
            img = self._preview_img  # the same video: its picture stays until the new one is in
        self._drop_parts()
        self.info, self.info_url, self._info_token = info, url, self.fetch_token
        self._paint_part_switch()
        self.last_report = info
        self.title_var.set(info["title"])
        # Your own file name: for one video only (a playlist keeps each video's title).
        self.title_entry.configure(state="disabled" if info.get("is_playlist") else "normal")
        self._preview_img = img
        self._preview_dur = None if info.get("is_playlist") else info.get("duration")
        if img is None:  # it may still be on its way (see _picture_arrived)
            self.thumb.configure(text="Loading the picture…" if info.get("thumbnail") else "No preview picture")
        try:
            self._redraw_preview()
        except Exception:  # noqa: BLE001
            LOG.error("preview picture failed:\n%s", traceback.format_exc())
        an = info.get("analysis")
        if an and an["versions"]:
            self._apply_versions(an["versions"])
        else:
            self._restore_menu()
        lost = self._restore_choices(kept) if kept else None
        if info.get("is_playlist") and not PLAYLISTS:
            self._set_state("⚠ " + engine.MANY_VIDEOS, AMBER)  # a link that turned out to be a list (playlists are off)
        elif info.get("problem"):
            self._set_state("⚠ " + info["problem"], AMBER)
        elif info.get("is_playlist"):
            self._set_state(f"Playlist · {info['count']} videos — ready to download", GREEN)
        elif not (an and an["versions"]):
            self._show_ready()
        if lost:
            self._set_state("⚠ " + lost, AMBER)

    def _kept_choices(self, url) -> Optional[dict]:
        """What was chosen for the video on screen, when `url` is that same video being read again."""
        if self.info is None or self.info_url != url:
            return None
        typed = self.title_var.get()
        now = self.parts[self.timeline.active] if self.part_on else []
        return {"part_on": self.part_on, "parts": [list(p) for p in self.parts], "duration": self._length(),
                "active": self.timeline.active, "version": self._hand_pick, "gone": bool(self._parts_gone),
                "typing": {w: self.time_vars[w].get() for w, sec in zip(("in", "out"), now)  # not used yet
                           if self.time_vars[w].get().strip() != parts_mod.fmt_time(sec)},
                "title": typed if typed != self.info.get("title") else None}

    def _restore_choices(self, kept) -> Optional[str]:
        """Put them back on the new answer. Returns what to say if the parts could not be kept as they were."""
        if kept["title"] is not None and not self.info.get("is_playlist"):
            self.title_var.set(kept["title"])
        if kept["version"] and self.versions:
            res, family = kept["version"]
            same = self.versions.get(res)
            if same:
                self._pick_version(next((v for v in same if v["family"] == family), same[0]))
        old, dur, gone = kept["parts"], self._length(), kept["gone"]
        if not old and not gone:
            return None
        if not self._parts_possible():
            return self._lose_parts(PARTS_NO_CUT) if kept["part_on"] or gone else None
        was_whole = bool(old) and parts_mod.is_whole(old, kept["duration"])
        self.parts = [[0.0, dur]] if was_whole else parts_mod.clean(old, dur)
        became_whole = not was_whole and parts_mod.is_whole(self.parts, dur)  # a part that is now all of it
        if gone or kept["part_on"] and (not self.parts or became_whole):
            # What the user chose is gone: the timeline shows the whole video, and Add to queue waits.
            self.parts = []
            self._set_part_mode(True)
            return self._lose_parts(PARTS_AGAIN if gone else PARTS_SHORTER)
        lost = not was_whole and (len(self.parts) != len(old)
                                  or any(abs(a - b) > 0.5 for p, q in zip(old, self.parts) for a, b in zip(p, q)))
        self.timeline.active, self.timeline.handle = max(0, min(kept["active"], len(self.parts) - 1)), "in"
        if kept["part_on"]:
            self._set_part_mode(True)
            # typed but not used yet: back in its box, for Add. Not if its part fell away (only the last ones can).
            for which, text in (kept["typing"] if kept["active"] < len(self.parts) else {}).items():
                self.time_vars[which].set(text)
                self.time_entries[which].icursor("end")
        self._want_part = None  # it has its timeline back (or the user chose Whole video meanwhile)
        return "The video's length changed, so check your parts." if lost else None

    def _lose_parts(self, why: str) -> str:
        """Part of it stays chosen without parts of the user's own: held until they choose, or take it all."""
        self._parts_gone, self._want_part = why, None
        self._paint_part_switch()
        return why

    def _picture_arrived(self, token, url, img):
        """The preview picture, some time after the rest: for the video if its answer is still the one on screen,
        and for any row that was added meanwhile."""
        if img is not None:
            for row in self.rows.values():
                if row.job.url == url and row.thumb_img is None:
                    row.thumb_url_seen = True
                    row.set_picture(img)
                    self._queue_changed()
        if url != self.info_url or token != self._info_token:
            return
        if img is not None:
            self._preview_img = img
            self._redraw_preview()
        elif self._preview_img is None:
            self.thumb.configure(text="No preview picture")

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
        win.after(150, lambda: raise_window(win, focus=True))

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
                lines += ["ALL STREAMS THE SITE OFFERED", ""] + ["  " + r for r in rep_["table"].splitlines()]
        else:
            lines += ["", "Paste a video link to see every stream the site offers for it."]
        tb.configure(state="normal")
        tb.delete("1.0", "end")
        tb.insert("1.0", "\n".join(lines))
        tb.configure(state="disabled")

    # ----------------------------------------------------------- queueing --- #
    def _download(self):
        url = engine.extract_url(self._url_text())
        if not url:
            self._answer("Paste a valid link first.", RED)
            self.url_entry.focus_set()
            return
        problem = self._link_problem(url)
        known = bool(self.info and self.info_url == url)
        if not problem and known and self.info.get("is_playlist") and not PLAYLISTS:
            problem = engine.MANY_VIDEOS
        if problem:
            self._answer("⚠ " + problem, AMBER)
            return
        if not known and (self.part_on or self._parts_gone) or self._want_part == url:
            # Another link was just typed (the timeline is still the old video's), or this one is being read and
            # parts were chosen for it.
            if self._want_part != url:
                self._want_part = url
                self._schedule_fetch_now()
            self._answer(READ_AGAIN if known else READ_FIRST, ACCENT)
            return
        if known and not self._take_times():
            self._reveal(self.state_row)
            return
        if known and self._parts_gone:  # (after _take_times: a time just typed is a choice)
            self._answer("⚠ " + self._parts_gone, AMBER)
            return
        opts = self._collect_options(use_versions=known)
        if known and self.info.get("is_playlist"):
            opts.playlist = True  # a playlist link (youtube.com/playlist?list=…) is always a playlist
        title = self.info["title"] if known else ""
        typed = self.title_var.get().strip() if known and not self.info.get("is_playlist") else ""
        if typed and typed != title and engine.safe_title(typed):
            opts.title = title = engine.safe_title(typed)  # before the check below: it names the file
        if known and self.part_on:
            chosen = parts_mod.clean(self.parts, self._length())
            opts.parts = [] if parts_mod.is_whole(chosen, self._length()) else chosen
        same = self._same_in_list(url, opts)
        if same is not None:
            if self._added == self._choice() and time.monotonic() - self._added_at < 1:
                return  # a double click
            self._answer(self._already(opts, same), AMBER)
            return
        self._persist()
        thumb, dur = (self._preview_img, self._preview_dur) if known else (None, None)
        size = ""
        if known and self.pick and opts.mode == "video" and self.pick.get("size"):
            size = "~" + engine.fmt_size(self._size_now())
        if opts.parts:
            dur = parts_mod.total(opts.parts)
        opts.tag = engine.new_tag()
        self._enqueue(Job(self.next_id, url, opts, title=title, cancel=threading.Event()),
                      thumb=thumb, duration=dur, size=size)
        # The video, its settings and its parts stay, ready for another version or another part of it.
        self._added, self._added_at = self._choice(), time.monotonic()
        self._answer("Added to the queue ✓", GREEN)

    def _answer(self, text, color):
        """What Add to queue has to say: scrolled into sight if the panel is scrolled."""
        self._set_state(text, color)
        self._reveal(self.state_row)

    def _choice(self) -> tuple:
        """Everything chosen on the left, to see whether it changed since it was added to the queue."""
        return (self._url_text(), self.title_var.get(), str(self._collect_options(use_versions=True)), self.part_on, str(self.parts),
                self.time_vars["in"].get(), self.time_vars["out"].get())

    def _same_in_list(self, url, opts, among=None):
        """The status of a row that makes the same file(s), if it is waiting, running or paused, also when it was
        added through another link to the same video. (Files of 1.9.0 and older have no code of their own: two such
        downloads at once would even write into each other's unfinished files.) `among`: only these rows, finished
        ones too, and what isn't sure counts as the same."""
        def sig(o):
            # Sound in any format or bitrate is made from the same downloaded file.
            what = () if o.mode == "audio" else (o.format_id or o.quality, o.codec if not o.format_id else "")
            if o.parts:  # other parts, or another sound format, are another file: these share nothing on the way
                what += (str(parts_mod.clean(o.parts)), *((o.audio_format, o.audio_bitrate) if o.mode == "audio" else ()))
            return (o.mode, what, o.playlist, o.title.lower(), os.path.normcase(os.path.abspath(o.out_dir or ".")))
        def alike(o):
            if sig(o) == sig(opts):
                return True
            if o.mode == "audio" or opts.mode == "audio" or o.parts or opts.parts \
                    or bool(o.format_id) == bool(opts.format_id):
                return False
            # One was added before the video's versions were known ("1080p"): it becomes the best one up to there.
            exact, wish = (o, opts) if o.format_id else (opts, o)
            will = self._will_pick(video, wish)
            return (exact.format_id == will or (will is None and among is not None)) \
                and sig(dataclasses.replace(wish, format_id=exact.format_id)) == sig(exact)
        video = engine.same_video(url)
        for r in self.rows.values() if among is None else among:
            if engine.same_video(r.job.url) == video and alike(r.job.opts) \
                    and (r.status in BUSY or r.status == "paused" or (among is not None and r.status == "done")):
                return {"queued": "waiting", "paused": "paused"}.get(r.status, "downloading")
        return None

    def _will_pick(self, video, o) -> Optional[str]:
        """The streams yt-dlp will take for a choice like "1080p, H.264" of this video; None when that isn't sure."""
        if not self.versions or not self.info_url or engine.same_video(self.info_url) != video \
                or engine.CODECS.get(o.codec) != "h264":
            return None
        cap, found = engine.QUALITIES.get(o.quality), [v for vs in self.versions.values() for v in vs if not v["hdr"]]
        fits = [v["height"] for v in found if not cap or v["height"] <= cap]
        best = [v for v in found if fits and v["height"] == max(fits) and v["family"] == "H.264"]
        return engine.format_selector(max(best, key=lambda v: v["fps"])) if best else None

    @staticmethod
    def _already(opts, status) -> str:
        if opts.mode == "audio" and not opts.parts:
            return f"This video's audio is already in the list ({status}). Add it again once that one is finished."
        return f"That download is already in the list ({status})."

    def _enqueue(self, job: Job, thumb=None, duration=None, size="", start=True, key=None, refresh=True):
        self.next_id = max(self.next_id, job.id) + 1
        if self._tour_step is None:
            self.list.grid()  # hidden during the tour while empty
        row = Row(self.list, job, self._cancel_row, self._retry_row, on_pause=self._pause_row,
                  on_remove=self._remove_row, thumb=thumb, duration=duration, size=size)
        row.key = key or row.key
        self.rows[job.id] = row
        if refresh:
            if self._page:  # the new one is on the first page
                self._turn_page(-self._page)
            else:
                self._refresh_tabs()
        if start:
            self.jobq.put(job)
        return row

    def _cancel_row(self, row: Row):
        row.job.cancel.set()
        self._go_on.discard(row.job.id)
        proc = self.active.get(row.job.id)
        if proc is not None and row.status != "paused":
            # Running, even if the row hasn't heard of it yet. "Stopping…" until it is sure that it has stopped.
            row.problem = ""
            row.update_state(status="fetching" if row.status == "queued" else row.status)
            self._stop_in_background(proc.stop, row.job.id)
        elif row.status in ("queued", "paused"):
            row.update_state(status="cancelled", detail="Cancelled")
            self._remove_files(row)  # of its paused run
        self._refresh_tabs()

    def _did_not_stop(self, row: Row, status=None):
        """It goes on, so it counts as running again and can be cancelled once more."""
        row.job.cancel.clear()
        row.problem = "It couldn't be stopped. Please try again."
        self._show_row(row, status=status or row.status)

    def _stop_in_background(self, work, jid=None) -> threading.Thread:
        def run():
            if work() is False and jid is not None:
                LOG.warning("job #%d couldn't be stopped", jid)
                self.events.put(("stuck", jid))
        t = threading.Thread(target=run, daemon=True)
        self._stopping = [x for x in self._stopping if x.is_alive()] + [t]
        t.start()
        return t

    def _remove_files(self, row: Row):
        """Remove the unfinished files of a row that isn't running, in the background."""
        job = row.job
        if not job.files:
            return

        def work():  # the names are only forgotten when the files are gone: else it is tried again at the next start
            engine.JobProcess(job).cleanup()
            job.files = still_there(job.files)
        row.cleaning = self._stop_in_background(work)

    def _pause_row(self, row: Row):
        """Stop the download but keep its unfinished files; Resume runs the same job again and yt-dlp
        continues from them."""
        proc = self.active.get(row.job.id)
        if proc is not None and row.status == "downloading" and row.can_pause:
            row.problem = ""
            self._go_on.discard(row.job.id)
            row.update_state(detail="Pausing…")
            self._stop_in_background(lambda: proc.stop(pause=True), row.job.id)

    def _retry_row(self, row: Row, resume: bool = False):
        old = row.job
        if resume:  # same row, same place: continue the paused download
            opts = dataclasses.replace(old.opts, resumed=True)
            job = Job(self.next_id, old.url, opts, title=old.title, cancel=threading.Event(),
                      files=list(old.files))  # so Cancel can still remove them
            self.next_id += 1
            self.rows.pop(old.id, None)
            row.job, row.note = job, ""
            self.rows[job.id] = row
            self._show_row(row, status="queued", detail="Waiting in queue…")
            self.jobq.put(job)
            self._refresh_tabs()
            return
        if row.raw is not None:  # nobody knows what was to be downloaded: its link goes to the left panel
            self._set_url_text(old.url)
            return
        same = self._same_in_list(old.url, old.opts)
        if same is not None:  # added again in the meantime
            self._set_state(self._already(old.opts, same), AMBER)
            return
        # A failed download goes on with what it has (the same code, the same files); otherwise it is a new one.
        # The sign-in is always the one chosen now: a failure often says to pick another.
        files = list(old.files) if row.status == "error" else []
        opts = dataclasses.replace(old.opts, cookies=self.ck_var.get(), resumed=bool(files),
                                   tag=old.opts.tag if files else engine.new_tag())
        job = Job(self.next_id, old.url, opts, title=old.title, cancel=threading.Event(), files=files)
        if row.cleaning is not None and row.cleaning.is_alive():
            self._first[job.id] = row.cleaning  # cancelled a moment ago: its files go first
        row.destroy()
        self.rows.pop(old.id, None)
        self._enqueue(job, thumb=row.thumb_img, duration=row.duration, size=row.size)

    def _remove_row(self, row: Row):
        if row.status in BUSY or row.status == "paused":
            return
        self._remove_files(row)  # a failed download keeps them for Try again
        self.rows.pop(row.job.id, None)
        row.destroy()
        self._refresh_tabs()

    def _clear_finished(self):
        """Only what is finished: a failed or cancelled row still has its link, and is removed by itself."""
        for jid in [i for i, r in self.rows.items() if r.status == "done"]:
            self.rows.pop(jid).destroy()
        self._refresh_tabs()

    # ------------------------------------------------ remembered list --- #
    def _queue_changed(self):
        if getattr(self, "_queue_save", None) is None and not self._closing and getattr(self, "_restored", False):
            self._queue_save = self.after(800, self._save_queue)

    def _save_queue(self) -> bool:
        """Write the Downloads list to queue.json (temporary file, then swapped in), oldest first. False when that
        didn't work: the window says so, and it is tried again until it does."""
        if getattr(self, "_queue_save", None) is not None:
            self.after_cancel(self._queue_save)
        self._queue_save = None
        try:
            if self._list_in_use:  # its rows first, or this save would replace them
                if not self._restore_queue(late=True):
                    raise ListInUse()
                self._list_in_use = False
            dropped, pictures = self._write_queue()
        except Exception as e:  # noqa: BLE001
            if self._save_error is None:  # once, not every few seconds
                LOG.warning("download list could not be saved:\n%s", traceback.format_exc())
            self._show_saved(why_not_saved(e))
            if not self._closing:
                self._queue_save = self.after(SAVE_AGAIN * 1000, self._save_queue)
            return False
        if self._save_error is not None:
            LOG.info("the download list is saved again")
            self._show_saved(None)
        for r in dropped:  # no longer in the list next time, so nothing could remove their files then
            if r.job.files:
                self._remove_files(r)
        try:  # pictures of rows no longer in the list; other files in a folder of that name aren't ours
            for name in os.listdir(THUMB_DIR):
                if re.fullmatch(r"[0-9a-f]{32}\.jpg", name) and name not in pictures:
                    os.remove(os.path.join(THUMB_DIR, name))
        except OSError:
            pass
        return True

    def _show_saved(self, why):
        """`why` the list can't be saved ("" = not known), or None when it is saved."""
        if why == self._save_error:
            return
        self._save_error = why
        if why is None:
            self.save_lbl.grid_remove()
            return
        self.save_lbl.configure(text=(
            "⚠ Your saved list can't be opened right now: another program is using it.\n"
            "The app keeps trying. Your downloads appear here as soon as it works.") if self._list_in_use else (
            f"⚠ Your list can't be saved right now{': ' + why if why else ''}.\n"
            "The app keeps trying. Leave it open so that nothing gets lost."))
        self.save_lbl.grid()

    def _write_queue(self) -> tuple:
        """(rows that no longer fit in the list, names of the pictures in use)"""
        rows, dropped = within_limit(sorted(self.rows.values(), key=lambda r: -r.order),
                                     lambda r: r.status in OVER)
        keep, out = set(), list(self._unread)
        for r in rows:
            if r.raw is not None:
                out.append(r.raw)
                keep.add(os.path.basename(str(r.raw.get("thumb"))))
                continue
            status = r.status
            if status in ("fetching", "downloading", "processing"):
                status = "queued"  # only while quitting can a running one get here; _stop_everything sets the rest
            # Unfinished files: of a paused run, one going on now, one that waits to be resumed, one that failed, or
            # one that was cancelled but couldn't be stopped (they are removed at the next start).
            proc = self.active.get(r.job.id)
            files = (proc.files if proc else r.job.files) if status != "done" else []
            entry = {"key": r.key, "url": r.job.url, "title": r.job.title, "opts": dataclasses.asdict(r.job.opts),
                     "status": status, "progress": round(r.progress, 4), "size": r.size, "detail": r.detail_text,
                     "note": r.note, "filepath": r.filepath, "duration": r.duration,
                     "files": list(files)}
            if r.thumb_img is not None:
                name = r.key + ".jpg"
                path = os.path.join(THUMB_DIR, name)
                if not os.path.exists(path):
                    try:
                        os.makedirs(THUMB_DIR, exist_ok=True)
                        r.thumb_img.convert("RGB").save(path, "JPEG", quality=85)
                    except OSError:
                        name = None
                if name:
                    entry["thumb"] = name
                    keep.add(name)
            out.append(entry)
        tmp = QUEUE_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump({"version": 1, "rows": out}, f, indent=1)
        for again in (True, True, False):
            try:
                os.replace(tmp, QUEUE_PATH)
                break
            except PermissionError:  # another program (a virus scanner) can hold the file for a moment
                if not again:
                    raise
                time.sleep(0.05)
        return dropped, keep

    @staticmethod
    def _set_queue_aside() -> bool:
        try:
            if os.path.exists(QUEUE_PATH + ".bad"):  # one from another time
                os.replace(QUEUE_PATH + ".bad", QUEUE_PATH + ".bad.old")
            os.replace(QUEUE_PATH, QUEUE_PATH + ".bad")
        except OSError:
            return not os.path.exists(QUEUE_PATH)
        return True

    def _set_entries_aside(self, bad: list):
        """Keep damaged entries, as they are, in queue.json.bad, next to those already in it."""
        path = QUEUE_PATH + ".bad"
        try:
            before = []
            if os.path.exists(path):
                try:
                    with open(path, encoding="utf-8") as f:
                        before = json.load(f)["rows"]
                    if not isinstance(before, list):
                        raise ValueError("not a list")
                except Exception:  # noqa: BLE001 - a whole damaged file from another time: keep that too
                    os.replace(path, path + ".old")
                    before = []
            with open(path + ".tmp", "w", encoding="utf-8") as f:
                json.dump({"version": 1, "rows": before + [e for e in bad if e not in before]}, f, indent=1)
            os.replace(path + ".tmp", path)
        except OSError:
            LOG.warning("damaged entries stay in queue.json:\n%s", traceback.format_exc())
            self._unread = bad

    def _restore_queue(self, late=False) -> bool:
        """Bring back the list from the last time: finished, failed and paused rows as they were, waiting
        ones back in the queue (they start by themselves). False when the file can't be read or set aside right now,
        because another program has it open: it is left as it is. `late`: a later try, with new rows in the list."""
        self._restored = True
        for pause in (0.1, 0.3, None):
            try:
                with open(QUEUE_PATH, "rb") as f:
                    text = f.read()
                break
            except FileNotFoundError:
                text = b'{"rows": []}'
                break
            except OSError:
                if pause is None:
                    if not late:
                        LOG.warning("download list can't be read right now:\n%s", traceback.format_exc())
                    return False
                time.sleep(0 if late else pause)
        try:
            entries = json.loads(text.decode("utf-8"))["rows"]
            if not isinstance(entries, list):  # an empty one is fine; nothing at all, or false, is damage
                raise ValueError("no list of downloads in it")
        except Exception:  # noqa: BLE001 - a damaged file: start with an empty list, keep the file
            LOG.warning("download list could not be read; set aside as queue.json.bad:\n%s",
                        traceback.format_exc())
            if not self._set_queue_aside():
                return False
            entries = []
        bad, keys, codes, added = [], set(), set(), list(self.rows.values())
        named = [f for e in entries if isinstance(e, dict) and isinstance(e.get("files"), list) for f in e["files"]]
        for e in within_limit(entries, lambda e: isinstance(e, dict) and e.get("status") in OVER)[0]:
            row = None
            try:
                v = read_entry(e)
                img = None
                if v["thumb"]:
                    try:
                        img = Image.open(os.path.join(THUMB_DIR, v["thumb"]))
                        img.load()
                    except Exception:  # noqa: BLE001 - picture gone: the row shows a dark box
                        img = None
                opts, status = v["opts"], v["status"]
                job = Job(self.next_id, v["url"], opts, title=v["title"], cancel=threading.Event(), files=v["files"])
                if v["raw"] is None and status != "done" and (status != "cancelled" or job.files):
                    if not opts.tag or opts.tag in codes:  # from 1.9.0 or older, or a copied entry
                        others = list(named)
                        for f in job.files:
                            others.remove(f)  # (once: another row can name it too)
                        engine.start_afresh(job, others)
                        v["progress"] = 0.0
                    codes.add(opts.tag)
                row = self._enqueue(job, thumb=img, duration=v["duration"], size=v["size"], start=False,
                                    key=None if v["key"] in keys else v["key"], refresh=False)
                keys.add(row.key)
                row.raw = v["raw"]
                if late:  # older than everything added since
                    row.order += 10 ** 9
                if status == "queued" and late and self._same_in_list(job.url, opts, among=added):
                    status, v["note"] = "paused", "You added this download again in the meantime. Press Resume to get it twice."
                if status == "queued":
                    self.jobq.put(job)
                    continue
                row.update_state(status=status, detail=v["detail"], note=v["note"], filepath=v["filepath"],
                                 progress=v["progress"])
                if status == "cancelled":  # its files, if it couldn't be stopped or cleaned up before the app closed
                    self._remove_files(row)
            except Exception:  # noqa: BLE001 - one bad entry never loses the rest, and isn't lost itself
                LOG.warning("a saved download could not be restored; kept in queue.json.bad:\n%s",
                            traceback.format_exc())
                bad.append(e)
                if row is not None:
                    self.rows.pop(row.job.id, None)
                    row.destroy()
        if bad:
            self._set_entries_aside(bad)
        if entries:
            LOG.info("restored %d download(s) from the last time", len(self.rows))
        self._refresh_tabs()
        return True

    def _row_picture(self, jid, url):
        """A row added before its lookup finished gets its picture once the download reports it."""
        def work():
            try:
                img = engine.prepare_thumbnail(engine.fetch_thumbnail(url), size=Row.THUMB)
            except Exception as e:  # noqa: BLE001 - the picture is optional
                LOG.info("job #%d: no picture (%s)", jid, e)
                return
            self.events.put(("row_pic", jid, img))
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------ worker --- #
    def _worker(self):
        while True:
            job: Job = self.jobq.get()
            self._wait_for_engine()  # not while its files are being replaced
            first = self._first.pop(job.id, None)
            if first is not None:  # tried again right after Cancel, whose clean-up is still going on
                first.join(engine.CLEANUP_WAIT + 10)
            proc = None
            while proc is None and not job.cancel.is_set():
                proc = self.active[job.id] = engine.JobProcess(job)
                if self._closing:  # Quit stopped a download, which freed this thread: the next one waits
                    self.active.pop(job.id, None)
                    proc = None
                    self._reopened.wait()  # usually for ever: the app ends
            if proc is None:
                self.events.put(("job", job.id, {"status": "cancelled", "detail": "Cancelled"}))
                continue
            LOG.info("job #%d start: %s (%s, format=%s%s)", job.id, job.url, job.opts.mode,
                     job.opts.format_id or job.opts.quality, ", resumed" if job.opts.resumed else "")

            def emit(_id=job.id, _job=job, _proc=proc, **k):
                for m in dict.fromkeys(k.pop("problems", None) or []):
                    LOG.warning("job #%d yt-dlp: %s", _id, m[:400])
                if k.get("status") in ("done", "error", "cancelled", "paused"):
                    LOG.info("job #%d %s: %s", _id, k["status"], k.get("detail"))
                    # What Try again and Resume go on with, or Remove and Cancel remove
                    _job.files = {"done": [], "cancelled": still_there(_proc.files)}.get(k["status"], list(_proc.files))
                self.events.put(("job", _id, k))

            try:
                proc.run(emit)
            except Exception as e:  # noqa: BLE001 - this thread must live on for the next download
                LOG.error("job #%d failed:\n%s", job.id, traceback.format_exc())
                emit(status="error", detail=f"The download couldn't start ({e}).")
            finally:
                self.active.pop(job.id, None)
                if proc.cleaned:
                    LOG.info("job #%d: removed unfinished files", job.id)

    def _come_forward(self):
        LOG.info("started again: this window comes forward")
        if self.state() == "iconic" and not TEST_BEHIND:
            self.deiconify()
        raise_window(self, focus=True)
        top = self.grab_current()
        if top is not None and top.winfo_toplevel() is not self:  # a question that waits for an answer
            raise_window(top.winfo_toplevel(), focus=True)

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
                        thumb, dur = fields.pop("thumb", None), fields.pop("duration", None)
                        before = row.status
                        row.update_state(**fields)
                        if dur and not row.duration:
                            row.set_picture(None, dur)
                        if thumb and not row.thumb_url_seen:
                            row.thumb_url_seen = True
                            self._row_picture(jid, thumb)
                        if row.status != before:
                            self._refresh_tabs()
                        if jid in self._go_on and row.status not in ACTIVE:
                            self._start_again(row)
                elif kind == "stuck":  # Windows couldn't end a download
                    row = self.rows.get(ev[1])
                    if row is not None and row.status in ACTIVE:
                        self._did_not_stop(row)
                        self._refresh_tabs()
                elif kind == "second_start":  # the app was started again: this is its window
                    if not self._closing or self._asking():
                        try:
                            self._come_forward()
                        finally:
                            ev[1]()
                elif kind == "frames":  # new pictures for the timeline
                    if ev[1] is self.frames and self.part_on:
                        self.timeline.new_pictures()
                        if self._frame_at:
                            self._redraw_preview()
                elif kind == "row_pic":
                    _, jid, img = ev
                    row = self.rows.get(jid)
                    if row is not None and row.winfo_exists():
                        row.set_picture(img)
                        self._queue_changed()
                elif kind == "info":
                    _, token, url, info, img = ev
                    if token == self.fetch_token:
                        added = self._added is not None and self._added == self._choice()
                        self._show_info(url, info, img)
                        if added:  # its details came in after it was added: still nothing changed by hand
                            self._added = self._choice()
                        if self._want_part == url:
                            self._set_part_mode(True)
                        self._want_part = None
                elif kind == "info_pic":
                    self._picture_arrived(*ev[1:])
                elif kind == "info_err":
                    _, token, url, msg = ev
                    if token == self.fetch_token:
                        self._want_part = None
                        if url != self.info_url:  # a video that was only read again stays, with its choices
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
                    if ev[1] == self._app_seq:  # an earlier check's late answer is out of date
                        self._app_checked(*ev[2:])
                elif kind == "app_dl":
                    if ev[1] == self._dl_token:  # nothing from a download that was replaced or dropped
                        self._app_dl_event(*ev[2:])
                elif kind == "update":
                    _, ok, why, version = ev
                    self._engine_updated(ok, why, version)
                elif kind == "engine_held":
                    self._set_state(HELD_DOWNLOAD, ACCENT)
            except Exception:  # noqa: BLE001
                LOG.error("event %r failed:\n%s", ev[0], traceback.format_exc())

    # ------------------------------------------------- first run & tour --- #
    def _first_run(self):
        """Once at start: the tour on a fresh install, What's new the first time a new version opens."""
        screen = appinfo.startup_screen(self.settings, self._had_settings, APP_VERSION)
        last = self.settings.get("last_version_seen")
        changed = False
        if not isinstance(last, str) or appinfo.is_newer(APP_VERSION, last):
            if screen == "whats_new":  # it lists everything since this one (1.4.0 had no such field yet)
                self.settings["updated_from"] = last if isinstance(last, str) else "1.4.0"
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
        card.grid(row=2, column=0, sticky="ew", pady=(12, 2))
        card.grid_columnconfigure(2, weight=1)
        self.tour_num = ctk.CTkLabel(card, text="1", width=56, font=font(40, "bold"), text_color=ACCENT)
        self.tour_num.grid(row=0, column=0, rowspan=2, padx=(16, 8), pady=12)
        ctk.CTkFrame(card, width=1, height=1, fg_color=BORDER).grid(row=0, column=1, rowspan=2, sticky="ns", pady=14)
        self.tour_count = ctk.CTkLabel(card, text="", font=font(12), text_color=MUTED, anchor="w")
        self.tour_count.grid(row=0, column=2, sticky="sw", padx=16, pady=(12, 0))
        self.tour_text = ctk.CTkLabel(card, text="", font=font(14), text_color=TEXT, anchor="w", justify="left",
                                      wraplength=400)
        # The sentence uses the card's real width (minus the number and the buttons).
        card.bind("<Configure>", lambda e: self._tour_wrap(e.width), add="+")
        self.tour_text.grid(row=1, column=2, sticky="nw", padx=16, pady=(0, 12))
        btns = self.tour_btns = ctk.CTkFrame(card, fg_color="transparent")
        btns.grid(row=0, column=3, rowspan=2, padx=(8, 16))
        plain = dict(width=76, height=34, corner_radius=10, font=font(13), fg_color="transparent",
                     border_width=1, border_color=BORDER, hover_color=BORDER, text_color=TEXT)
        ctk.CTkButton(btns, text="Skip", command=self.end_tour, **plain).pack(side="left", padx=(0, 8))
        self.tour_back = ctk.CTkButton(btns, text="Back", command=lambda: self._tour_go(-1), **plain)
        self.tour_back.pack(side="left", padx=(0, 8))
        self.tour_next = ctk.CTkButton(btns, text="Next", width=84, height=34, corner_radius=10,
                                       font=font(13, "bold"), fg_color=ACCENT, hover_color=ACCENT_HOVER,
                                       text_color=ON_ACCENT, command=lambda: self._tour_go(1))
        self.tour_next.pack(side="left")
        card.grid_remove()
        # A 2 px ring around the control a step talks about: four thin strips placed around it.
        self._ring = [tk.Frame(self, bg=ACCENT, highlightthickness=0, bd=0) for _ in range(4)]

    def _tour_wrap(self, card_w):
        """Wrap the sentence to the room left between the number and the buttons, measured rather than
        guessed (Windows draws the buttons wider, and a guess let the sentence run under them)."""
        sc = ctk.ScalingTracker.get_widget_scaling(self)
        used = self.tour_num.winfo_reqwidth() + self.tour_btns.winfo_reqwidth()
        room = max(200, int((card_w - used) / sc) - (16 + 8 + 1 + 16 + 16 + 8 + 16 + 12))
        if self.tour_text.cget("wraplength") != room:
            self.tour_text.configure(wraplength=room)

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
        target = getattr(self, name)
        self._reveal(target)
        self._place_ring(target)

    def _place_ring(self, target):
        """The ring around the step's control; none while the control is scrolled out of sight."""
        if str(target).startswith(str(self.left_inner) + "."):
            top, bottom = self._in_sight(target)
            if top < self._left_top or self._left_overflow() and bottom > self._left_top + self.left_view.winfo_height():
                for r in self._ring:
                    r.place_forget()
                return
        gap = 4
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
            raise_window(self.about)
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
            return f"Version {latest} is out. Updating keeps downloads working.", MUTED
        if st == "updating":
            return "Downloading and installing. This can take a minute; new downloads wait for it.", MUTED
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

    # What belongs to the app's own update (class values: there is one window).
    app_dl_release: dict = {}  # the release the download in app_dl belongs to, as app_release
    _app_seq = 0  # the newest check: earlier answers are ignored
    _dl_token = 0  # the newest download: earlier ones stop and are ignored

    def check_app(self):
        """Is a newer YT Downloader published on GitHub? (in the background)"""
        self.app_update = ("checking",)
        self._app_seq += 1
        seq = self._app_seq

        def work():
            try:
                r = appinfo.latest_app_release_info(GITHUB_REPO)
            except appinfo.NoRelease:
                r = {"version": "", "page": None, "setup_url": None, "notes": None}
            except Exception as e:  # noqa: BLE001 - offline, odd answer: "couldn't check"
                self.events.put(("app_latest", seq, None, None, str(e)))
                return
            newer = bool(r["version"]) and appinfo.is_newer(r["version"], APP_VERSION)
            if newer:
                r["changes"] = appinfo.release_changes(GITHUB_REPO, r, APP_VERSION)
            self.events.put(("app_latest", seq, r["version"], r["page"], None, r["setup_url"], r["notes"], r))

        threading.Thread(target=work, daemon=True).start()

    def _app_checked(self, version, page, err, setup_url=None, notes=None, more=None):
        """The newest release. version None: couldn't check, and what is ready stays; "": there is no release.
        more: what else is known of it (digest, size, changes)."""
        if version is None:
            LOG.info("app update check failed: %s", err)
            self.app_update = ("offline",)
        elif version and appinfo.is_newer(version, APP_VERSION):
            self.app_update = ("available", version, page)
            self.app_release = {**(more or {}), "version": version, "setup_url": setup_url,
                                "notes": list(notes or [])}
            # What was fetched stays only while the release still offers that very file: same version, asset
            # and checksum. Without a checksum nothing is fetched or started: About offers the release page.
            digest = self.app_release.get("digest")
            dl = self.app_dl
            same = bool(dl[0] != "idle" and dl[1] == version and setup_url and digest
                        and self.app_dl_release.get("digest") == digest)
            if same:
                self.app_dl_release = dict(self.app_release)
            elif dl[0] != "idle":
                self._drop_download()
            # A damaged download isn't fetched again by itself, only with "Try again".
            done = same and (dl[0] in ("downloading", "ready") or (dl[0] == "failed" and dl[2] == "damaged"))
            if INSTALLED and setup_url and digest and not done:
                self._download_update()
        else:  # nothing newer than this copy (any more)
            self.app_update = ("current",)
            self.app_release = {}
            self._drop_download()
        # Earlier updates' installers, about 90 MB each. Only here, by an answer that counts: a late, older
        # check must not remove what a newer one just fetched.
        if INSTALLED and version is not None and not self._closing:
            temp = tempfile.gettempdir()
            newer = self.app_update[0] == "available"
            appinfo.remove_old_installers(temp, appinfo.installer_path(temp, version) if newer else None)
        self._render_engine()

    # ------------------------------------------- app updates (installed) --- #
    _dl_lock = threading.Lock()  # around _dl_token and around putting a finished installer in its place

    def _drop_download(self):
        with self._dl_lock:
            self._dl_token += 1
        self.app_dl, self.app_dl_release = ("idle",), {}

    def _download_update(self):
        """Fetch the newest release's installer in the background; About then offers "Restart to update"."""
        release = dict(self.app_release)
        v, url = release.get("version"), release.get("setup_url")
        digest, size = release.get("digest"), release.get("size")
        if not v or not url or not digest or (self.app_dl[0] == "downloading" and self.app_dl[1] == v
                                and self.app_dl_release.get("digest") == digest):
            return
        with self._dl_lock:
            self._dl_token += 1
            token = self._dl_token
        dest = appinfo.installer_path(tempfile.gettempdir(), v)
        self.app_dl, self.app_dl_release = ("downloading", v, None), release
        self._render_engine()
        last = [0.0]

        def progress(frac):
            if token != self._dl_token:
                raise appinfo.Superseded()
            now = time.time()
            if now - last[0] >= 0.25:
                last[0] = now
                self.events.put(("app_dl", token, "downloading", v, frac))

        def publish(part, path):
            with self._dl_lock:  # no newer download can take over between this look and the swap
                if token != self._dl_token:
                    raise appinfo.Superseded()
                os.replace(part, path)

        def work():
            try:
                if appinfo.verify_installer(dest, digest, size):  # fetched at an earlier start
                    LOG.info("app update %s is already downloaded", v)
                else:
                    LOG.info("downloading app update %s", v)
                    appinfo.download_file(url, dest, progress, digest=digest, size=size, publish=publish)
                self.events.put(("app_dl", token, "ready", v, dest))
            except appinfo.Superseded:
                LOG.info("app update %s: stopped, a newer download took over", v)
            except appinfo.Damaged as e:
                LOG.warning("app update %s is damaged: %s", v, e)
                self.events.put(("app_dl", token, "failed", v, "damaged"))
            except Exception as e:  # noqa: BLE001
                self.events.put(("app_dl", token, "failed", v, str(e)))

        threading.Thread(target=work, daemon=True).start()

    def _app_dl_event(self, state, version, value):
        if self.app_dl[0] in ("ready", "failed") and state == "downloading":
            return  # a late progress tick
        if state != "downloading":
            LOG.info("app update %s: %s %s", version, state, value)
        self.app_dl = (state, version, value)
        self._render_engine()

    def _update_info(self) -> dict:
        """The release that goes with what About shows: the download's own, otherwise the newest checked."""
        if self.app_dl[0] != "idle" and self.app_dl_release.get("version") == self.app_dl[1]:
            return self.app_dl_release
        return self.app_release

    def show_update_notes(self):
        """ "See what's new" before updating: every version after this one, or the release page if unknown."""
        info = self._update_info()
        v = self.app_dl[1] if self.app_dl[0] != "idle" else (self.app_update + (None, None))[1]
        page = info.get("page") or (self.app_update[2] if self.app_update[0] == "available"
                                    else f"{GITHUB_URL}/releases/latest")
        sections, general = info.get("changes") or ([(v, info["notes"])] if info.get("notes") else [], False)
        if not sections and not general:
            webbrowser.open(page)
            return
        several = len(sections) > 1 or bool(sections and sections[0][0] != v)
        ready = self.app_dl[0] == "ready"
        WhatsNewDialog(self.about if self.about is not None and self.about.winfo_exists() else self,
                       f"What's new since {APP_VERSION}" if several else f"What's new in {v}",
                       sections, general, several, "Later" if ready else "Close",
                       "Restart to update" if ready else "Release page",
                       on_confirm=self.restart_to_update if ready else (lambda: webbrowser.open(page)))

    def restart_to_update(self):
        if self.app_dl[0] != "ready":
            return

        waiting = self._busy_rows()
        if waiting:
            running = [r for r in waiting if r.status != "queued"]
            ConfirmDialog(self, "Update while downloading?" if running else "Restart to update?",
                          self._update_warning(running), "Keep downloading" if running else "Not now",
                          "Update now", on_confirm=lambda offer=self._offer(): self._run_update(offer))
            return
        self._run_update()

    def _offer(self) -> tuple:
        """The update that is ready now: what the user says yes to."""
        info = self._update_info()
        return self.app_dl, info.get("digest"), info.get("size")

    def _release_news(self):
        """Take in what the last check of the releases said, also while the app is closing."""
        others = []
        while True:
            try:
                ev = self.events.get_nowait()
            except queue.Empty:
                break
            if ev[0] == "app_latest" and ev[1] == self._app_seq:
                self._app_checked(*ev[2:])
            elif ev[0] == "app_dl" and ev[1] == self._dl_token:
                self._app_dl_event(*ev[2:])
            elif ev[0] not in ("app_latest", "app_dl"):
                others.append(ev)
        for ev in others:
            self.events.put(ev)

    @staticmethod
    def _update_warning(running) -> str:
        """What closing for the update really does to the downloads running now (see _quit_now)."""
        paused = sum(1 for r in running if r.can_pause and r.status == "downloading")
        parts = sum(1 for r in running if not r.can_pause)
        finishing = sum(1 for r in running if r.can_pause and r.status == "processing")
        said = []
        if paused:
            said.append("Your running download will be paused, and you can resume it." if paused == 1 else
                        f"Your {paused} running downloads will be paused, and you can resume them.")
        if parts:
            said.append("The download of parts of a video will start again from the beginning." if parts == 1 else
                        "Downloads of parts of a video will start again from the beginning.")
        if finishing:
            said.append("A download that is just being finished will start again from the beginning." if finishing == 1
                        else "Downloads that are just being finished will start again from the beginning.")
        end = ("YT Downloader opens again by itself in about a minute. Your list and the downloads waiting in it "
               "are kept.")
        return " ".join(said) + "\n\n" + end if said else end

    def _run_update(self, offer=None):
        """`offer`: what was ready when the question was asked."""
        accepted, digest, size = offer or self._offer()
        if accepted[0] != "ready":
            return
        v, path = accepted[1], accepted[2]

        def still_good() -> bool:
            """Still the release that was accepted, and still that very file? If not, say so and stay open."""
            self._release_news()
            if self.app_dl != ("ready", v, path) or self._update_info().get("digest") != digest:
                self._set_state("The update wasn't installed: the release changed meanwhile. See About.", AMBER)
                self.open_about()
                return False
            if appinfo.verify_installer(path, digest, size):
                return True
            LOG.warning("the installer for %s is no longer the right file; removed", v)
            try:
                os.remove(path)
            except OSError:
                pass
            self.app_dl = ("failed", v, "damaged")
            self._render_engine()
            self.open_about()
            return False

        def start() -> bool:
            # Stopping the downloads and a question can take any time: look again right before starting it.
            if not still_good():
                return False
            try:
                # /UPDATE: the installer skips its welcome page, waits for this window to close, installs over
                # this copy and opens the new version. Started on its own so it outlives this process. One string,
                # not a list: /D= (this copy's folder) has to come last and without quotes, spaces and all.
                subprocess.Popen(f'"{path}" /UPDATE /D={APP_DIR}', close_fds=True,
                                 creationflags=getattr(subprocess, "DETACHED_PROCESS", 0)
                                 | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
            except OSError as e:
                LOG.warning("could not start the installer: %s", e)
                self.app_dl = ("failed", v, "not started")
                self._render_engine()
                self.open_about()  # the app stays open and says so
                return False
            LOG.info("restarting to update to %s", v)
            return True

        if still_good():  # not stopping the downloads for a file that can't be used
            self._quit_now(then=start)  # downloads are stopped and the list saved first

    def _engine_checked(self, latest, err):
        if self.engine_state == "updating":
            return
        if latest is None:
            LOG.info("engine update check failed: %s", err)
            self._set_engine("offline")
            return
        self.engine_latest = latest
        self._set_engine("available" if appinfo.is_newer(latest, self.engine_installed) else "current")

    # Cleared while the engine is updated: its files are being replaced, so no helper may start meanwhile.
    engine_free = threading.Event()
    engine_free.set()
    _held_lookup = False
    _engine_stuck = False

    def _wait_for_engine(self):
        """For a worker: hold its download until the engine update is over."""
        if not self.engine_free.is_set():
            self.events.put(("engine_held",))
            self.engine_free.wait()

    def _hold_lookup(self):
        self._held_lookup = True
        if self.info is not None and self.info_url == self._lookup_url:  # read again: it stays, with its choices
            if self.part_on:
                self._want_part = self._lookup_url
        else:
            self._reset_preview("Updating the engine…")
        self._set_state("The video is looked up when the engine update is done.", ACCENT)

    def _release_engine(self):
        with self._probe_lock:
            self.engine_free.set()
        if self.p_state.cget("text") == HELD_DOWNLOAD:
            self._set_state("")
        if self._held_lookup:
            self._held_lookup = False
            self._start_fetch()

    def _update_engine(self):
        if getattr(sys, "frozen", False) or self.engine_state == "updating" or self._engine_stuck:
            return
        if self.active or self._busy_rows():
            self.engine_msg = ("Wait until the downloads finish, then update the engine.", AMBER)
            self._render_engine()
            return
        self._set_engine("updating")
        with self._probe_lock:  # the lock a lookup starts under: none can slip in after this
            self.engine_free.clear()
            lookups = list(self._probes.values())
        url = engine.extract_url(self._url_text())
        # A link being looked up or read again, or about to be: stopped, and done again afterwards.
        if lookups or (url and url != self.info_url):
            self._start_fetch()
        py = sys.executable

        def work():
            # run.bat holds the same lock: never two of us changing .venv at once.
            lock = appinfo.lock_setup(sys.prefix)
            if lock is None:
                why = ("another setup or update of YT Downloader is running, or its folder can't be written to. "
                       "Try again when it's done.")
                self.events.put(("update", False, why, None))
                return
            try:
                update()
            except StillRunning:  # keeps the lock: nobody may touch .venv before this app, and pip with it, is gone
                self.events.put(("update", None, "part of it is still running. Close YT Downloader and start it again.",
                                 None))
                return
            except BaseException:
                appinfo.unlock_setup(lock)
                raise
            appinfo.unlock_setup(lock)

        def update():
            no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            why = ""
            try:
                # Asked twice: the first answer can be "no" only because another thread was ending it too.
                if not all([engine.kill_tree(p) or engine.kill_tree(p) for p in lookups]):
                    raise RuntimeError("a lookup didn't stop. Try again in a moment.")
                # Only in a job object: pip can't go on after this app is gone. run.bat then repairs what's half done.
                try:
                    pip = winjob.start([py, "-m", "pip", "install", "-U", "-q", "yt-dlp[default]", "deno"], grouped=True,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace",
                                       creationflags=no_window)
                except OSError as e:
                    LOG.warning("engine update: pip didn't start: %s", e)
                    raise RuntimeError("this PC didn't let it start safely. run.bat also updates the engine.") from e
                try:
                    err = pip.communicate(timeout=300)[1]
                finally:
                    end = time.monotonic() + PIP_END
                    while not engine.kill_tree(pip):  # the lock and the closed gate stay until all of it is gone
                        LOG.warning("engine update: pip hasn't stopped yet")
                        if time.monotonic() > end:
                            raise StillRunning
                if pip.returncode != 0:
                    why = (err.strip().splitlines() or ["unknown reason"])[-1][:160]
            except StillRunning:
                raise
            except Exception as e:  # noqa: BLE001
                why = str(e)
            try:
                # This window still has the old engine loaded; a fresh Python must really load the one that is
                # there now and say its version, also after a failed install.
                v = subprocess.run([py, "-c", "import yt_dlp; yt_dlp.YoutubeDL; print(yt_dlp.version.__version__)"],
                                   capture_output=True, text=True, timeout=60, creationflags=no_window)
                version = v.stdout.strip() if v.returncode == 0 else ""
            except Exception:  # noqa: BLE001
                version = ""
            if not version[:1].isdigit():
                why = ("the engine no longer loads. Press Update engine again; if that doesn't help, close the "
                       "app and start it with run.bat, which repairs it.")
            self.events.put(("update", not why, why, version or None))

        threading.Thread(target=work, daemon=True).start()

    def _engine_updated(self, ok, why, version):
        if ok is None:  # it can't be ended: lookups and downloads keep waiting
            self._engine_stuck = True
        else:
            self._release_engine()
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
                      fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=ON_ACCENT,
                      command=w.destroy).pack(anchor="e")
        w.bind("<Return>", lambda e: w.destroy())
        w.bind("<Escape>", lambda e: w.destroy())
        w.mainloop()
    except Exception:  # noqa: BLE001
        pass


class OneWindow:
    """One open window per settings folder: two would start each other's downloads again and overwrite each other's
    list. The first one owns a Windows mutex, which Windows frees when its process ends, also in a crash."""
    WAIT = 30  # seconds a second start waits for the first window to answer, or to finish closing

    def __init__(self, folder: str):
        self.k = None
        if sys.platform != "win32":
            return
        try:
            import ctypes
            from ctypes import wintypes as w
            k = ctypes.WinDLL("kernel32")
            for name, args in (("CreateMutexW", (w.LPVOID, w.BOOL, w.LPCWSTR)), ("SetEvent", (w.HANDLE,)),
                               ("CreateEventW", (w.LPVOID, w.BOOL, w.BOOL, w.LPCWSTR)), ("ResetEvent", (w.HANDLE,)),
                               ("WaitForSingleObject", (w.HANDLE, w.DWORD)), ("ReleaseMutex", (w.HANDLE,)),
                               ("WaitForMultipleObjects", (w.DWORD, ctypes.POINTER(w.HANDLE), w.BOOL, w.DWORD))):
                getattr(k, name).argtypes = args
                getattr(k, name).restype = {"Cr": w.HANDLE, "Wa": w.DWORD}.get(name[:2], w.BOOL)
            path = os.path.normcase(os.path.realpath(folder))
            name = "Local\\YT Downloader " + hashlib.sha1(path.encode("utf-8", "replace")).hexdigest()
            self.mutex = k.CreateMutexW(None, False, name)
            self.asked = k.CreateEventW(None, False, False, name + " asked")  # "come forward, please"
            self.seen = k.CreateEventW(None, False, False, name + " seen")  # "I did"
            if self.mutex and self.asked and self.seen:
                self.k = k
        except Exception:  # noqa: BLE001 - this must never keep the app from opening
            LOG.warning("no check for a second window:\n%s", traceback.format_exc())

    def mine(self) -> bool:
        """True: this process is the one with the window. False: another one is, and it has come forward."""
        if self.k is None:
            return True
        got = (0, 0x80)  # free, or left behind by a crash
        if self.k.WaitForSingleObject(self.mutex, 0) in got:
            return True
        import ctypes
        ctypes.windll.user32.AllowSetForegroundWindow(-1)  # only the program just started may hand this on
        self.k.ResetEvent(self.seen)
        self.k.SetEvent(self.asked)
        # A window that is closing (Quit, an update) doesn't answer; when it is gone, this start goes on.
        both = (ctypes.c_void_p * 2)(self.mutex, self.seen)
        return self.k.WaitForMultipleObjects(2, both, False, self.WAIT * 1000) in got

    def answer(self, events) -> None:
        """From now on, tell the window (App.events) when the app is started again."""
        def listen():
            while self.k.WaitForSingleObject(self.asked, 0xFFFFFFFF) == 0:
                events.put(("second_start", lambda: self.k.SetEvent(self.seen)))
        if self.k is not None:
            threading.Thread(target=listen, daemon=True).start()

    def let_go(self) -> None:
        if self.k is not None:
            self.k.ReleaseMutex(self.mutex)


def main():
    one = OneWindow(DATA_DIR)
    if not one.mine():
        LOG.info("already open; this second start ends")
        return
    try:
        app = App()
        one.answer(app.events)
        app.mainloop()
    except Exception:
        one.let_go()  # the notice below may stay open; the app can be started again meanwhile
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
