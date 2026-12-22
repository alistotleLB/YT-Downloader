"""YT Downloader — paste a link, pick a quality, download. Powered by yt-dlp."""
from __future__ import annotations

APP_VERSION = "1.8.0"  # the one place the version is written
GITHUB_REPO = "alistotleLB/YT-Downloader"
GITHUB_URL = f"https://github.com/{GITHUB_REPO}"

import dataclasses
import uuid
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
import tkinter.font as tkfont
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
PARALLEL = 2  # downloads running at the same time
# Playlist downloads are switched off for now (Ali, 2026-12-05): a playlist link shows a warning, and a
# video link with list= downloads that one video. The playlist code stays; set True to bring it back.
PLAYLISTS = False
NO_PLAYLISTS = "Downloading playlists is not supported yet."

# --------------------------------------------------------------------------- #
# Look & feel
# --------------------------------------------------------------------------- #
# Dark neutral with one amber accent (Ali's mockup, 2026-12-05). Amber is for actions, selection and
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
QUEUE_MAX = 300  # rows kept between starts (newest)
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
        text = engine.fmt_duration(duration)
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
        color = TEXT if on else MUTED
        self.lbl.configure(text_color=color)
        self.chev.configure(image=icon(self._chev_name, 18, color))
        if self.icon_lbl is not None:
            self.icon_lbl.configure(image=icon(self._icon_name, 20, color))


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
        return fmt if o.audio_format == "wav" else f"{fmt} · {o.audio_bitrate} kbps"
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
    return " · ".join(p for p in parts if p)


LEFT_W = 400  # the New download panel
COMPACT_SAVES = 50  # height the tight spacing gains in a short window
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
    """One download: picture, title and format, then its progress or result, then its buttons."""
    THUMB = (120, 68)

    def __init__(self, master, job: Job, on_cancel, on_retry, on_pause=None, on_remove=None,
                 thumb=None, duration=None, size=""):
        super().__init__(master, fg_color="transparent", corner_radius=0)
        self.job = job
        self.status = "queued"
        self.filepath = None
        self.detail_text = ""
        self.paused_proc = None  # the stopped JobProcess of a paused download (its unfinished files)
        self._on_cancel, self._on_retry = on_cancel, on_retry
        self._on_pause, self._on_remove = on_pause, on_remove
        self.thumb_img, self.duration, self.size = thumb, duration, size
        self.thumb_url_seen = thumb is not None
        self.thumb_size = self.THUMB
        self.key = uuid.uuid4().hex  # names its saved picture
        self.order = 0
        self.grid_columnconfigure(1, weight=1)

        self.pic = ctk.CTkLabel(self, text="", width=self.THUMB[0], height=self.THUMB[1])
        self.pic.grid(row=0, column=0, rowspan=2, padx=(10, 16), pady=12, sticky="w")
        self._draw_pic()

        mid = ctk.CTkFrame(self, fg_color="transparent")
        mid.grid(row=0, column=1, sticky="ew")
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
        self.bar.set(0)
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
        self._show_status()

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
        self._draw_pic()

    def _refresh_meta(self):
        base = describe_options(self.job.opts)
        t = self._elide(" · ".join(x for x in (base, self.size) if x), 13)
        if t != self.meta.cget("text"):
            self.meta.configure(text=t)

    def fit(self, width=None):
        """Fit the title (cut with '…') and the error text to the row's real width."""
        if width is None:
            width = self.master.winfo_width()
        scale = ctk.ScalingTracker.get_widget_scaling(self)
        w = int(width / scale)
        if w == getattr(self, "_fit_w", None) or w < 50:
            return  # nothing changed (or not laid out yet): doing it again could start a resize loop
        self._fit_w = w
        # a narrow window gets a smaller picture and a narrower progress column (with a margin, so a
        # scrollbar appearing can't flip it back and forth)
        was = getattr(self, "_narrow", False)
        narrow = w < 840 if was else w < 800
        self._narrow = narrow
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
        act = {"downloading": ("pause", self._on_pause is not None),
               "paused": ("play", True),
               "done": ("folder", bool(self.filepath)),
               "error": ("rotate-ccw", True),
               "cancelled": ("rotate-ccw", True),
               "fetching": ("x", True),
               "processing": ("x", True)}.get(s)
        if act and act[1]:
            self.act.configure(image=icon(act[0], 20 if act[0] in ("pause", "play") else 22, TEXT), state="normal")
            self.act.grid()
        else:
            self.act.grid_remove()
        self._show_msg()

    def _show_msg(self):
        """A failure says why (at most 3 lines; the whole message is in the ⋯ menu), and a finished
        playlist or skipped file says so."""
        s = self.status
        text, color = "", SUB
        if s in ("error", "cancelled") and self.detail_text and self.detail_text != "Cancelled":
            text, color = self.detail_text, RED if s == "error" else MUTED
        elif s == "done" and any(w in self.detail_text for w in ("Already", "unavailable", " videos")):
            keep = [p for p in self.detail_text.split(" · ")
                    if any(w in p for w in ("Already", "already", "unavailable", " videos"))]
            text = " · ".join(keep)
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
        if s == "downloading" and self._on_pause:
            self._on_pause(self)
        elif s == "paused":
            self._on_retry(self, resume=True)
        elif s in ("fetching", "processing"):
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
        if s == "downloading" and self._on_pause:
            items.append(("Pause", lambda: self._on_pause(self)))
        if s == "paused":
            items.append(("Resume", lambda: self._on_retry(self, resume=True)))
        if s in BUSY or s == "paused":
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
        if "title" in f and f["title"] and not self.job.opts.title:
            self.job.title = f["title"]
            self._set_title(f["title"])
        if "filepath" in f:
            self.filepath = f["filepath"]
        if "size" in f and f["size"]:
            self.size = f["size"]
            self._refresh_meta()
        if "detail" in f:
            self.detail_text = f["detail"]
        if "status" in f:
            self.status = f["status"]
            if self.status in ("done", "processing"):
                self.bar.set(1.0)
            if self.status == "fetching":
                self.bar.set(0)
            if self.status == "queued":
                self.bar.set(0)
        if "progress" in f and self.status in ("downloading", "paused", "done", "processing"):
            self.bar.set(max(0.0, min(1.0, f["progress"])))
        s = self.status
        if s == "downloading":
            pct = f"{self.bar.get() * 100:.0f}%"
            self.pct.configure(text=pct, text_color=TEXT)
            self.speed.configure(text_color=SUB, font=self._f13)
            if "speed" in f or "eta" in f:
                bits = []
                if f.get("item"):
                    bits.append(f"{f['item'][0]} of {f['item'][1]}")
                bits += [f.get("speed") or "", fmt_left(f.get("eta"))]
                self.speed.configure(text="  ·  ".join(b for b in bits if b))
            elif "detail" in f:
                self.speed.configure(text=f["detail"])
            self.bar.configure(progress_color=ACCENT)
        elif s == "fetching":
            self.pct.configure(text="Starting…", text_color=TEXT)
            self.speed.configure(text_color=SUB, font=self._f13)
            self.speed.configure(text=self.detail_text if "detail" in f else "")
            self.bar.configure(progress_color=ACCENT)
        elif s == "processing":
            self.pct.configure(text="Finishing…", text_color=TEXT)
            self.speed.configure(text_color=SUB, font=self._f13)
            self.speed.configure(text=self.detail_text)
            self.bar.configure(progress_color=ACCENT)
        elif s == "paused":
            self.pct.configure(text=f"Paused  ·  {self.bar.get() * 100:.0f}%", text_color=SUB)
            # YouTube's download links expire after a few hours, so a long pause may have to start over.
            self.speed.configure(text="Paused downloads might not resume properly after an hour", font=self._f12,
                                 text_color=AMBER, wraplength=self._st.cget("width") - 8)
            self.bar.configure(progress_color="#8A6A2A")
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
        ctk.CTkLabel(wn, text=f"What's new in {APP_VERSION}", font=font(15, "bold"), text_color=TEXT,
                     anchor="w").grid(row=0, column=0, sticky="w", padx=18, pady=(14, 0))
        self.notes = ctk.CTkTextbox(wn, fg_color=CARD, text_color=TEXT, font=font(13), wrap="word",
                                    border_width=0, activate_scrollbars=True)
        self.notes.grid(row=1, column=0, sticky="nsew", padx=(10, 6), pady=(2, 10))
        self._fill_notes()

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
                                      text_color=ON_ACCENT if needs else TEXT, text_color_disabled=MUTED)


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
        if TEST_BEHIND:
            open_behind(self)
        ctk.set_appearance_mode("dark")
        self.title("YT Downloader")
        # As large as the mockup where the screen allows it, never larger than the screen.
        w = min(1320, self.winfo_screenwidth() - 80)
        h = min(840, self.winfo_screenheight() - 110)
        self.geometry(f"{max(1040, w)}x{max(680, h)}")
        self.minsize(1040, 680)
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
        self.active: dict = {}  # job id -> engine.JobProcess, for the downloads running now
        self.paused: dict = {}  # job id -> the stopped JobProcess of a paused download
        self._closing = False
        self._stopping: list = []  # threads that end a cancelled download; Quit waits for them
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
            self._restore_queue()
        except Exception:  # noqa: BLE001 - a saved list must never stop the app from opening
            LOG.error("the saved download list broke the start; set aside as queue.json.bad:\n%s",
                      traceback.format_exc())
            for r in list(self.rows.values()):
                r.destroy()
            self.rows.clear()
            self.paused.clear()
            while not self.jobq.empty():
                self.jobq.get_nowait()
            self._set_queue_aside()
            self._restored = True
            self._refresh_tabs()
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
        self.sub_lang_vars = {code: ctk.BooleanVar(value=code in ("en", "ar")) for code in engine.SUB_LANGS}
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
        inner = ctk.CTkFrame(left, fg_color="transparent")
        inner.pack(fill="both", expand=True, padx=20, pady=(16, 20))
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

        t = self._label(inner, "Title")
        t.pack(**P, pady=(10, 4))
        self._gaps = [(t, (10, 4), (4, 2))]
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

        t = self._label(inner, "Subtitles")
        t.pack(**P, pady=(14, 4))
        self._gaps.append((t, (14, 4), (6, 2)))
        self.sub_field = Field(inner, command=self._sub_menu, icon_name="captions", chevron="chevron-right")
        self.sub_field.pack(**P)
        t = self._label(inner, "Destination")
        t.pack(**P, pady=(14, 4))
        self._gaps.append((t, (14, 4), (6, 2)))
        self.dir_field = Field(inner, command=self._browse, icon_name="folder", chevron="chevron-right")
        self.dir_field.pack(**P)
        self.dir_var.trace_add("write", lambda *_: self.dir_field.set(short_path(self.dir_var.get())))

        self.dl_btn = ctk.CTkButton(inner, text="Add to queue", height=52, corner_radius=10, font=font(18, "bold"),
                                    fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=ON_ACCENT,
                                    image=icon("download", 24, ON_ACCENT), compound="left", command=self._download)
        self.dl_btn.pack(side="bottom", fill="x", pady=(18, 0))
        self._gaps.append((self.dl_btn, (18, 0), (10, 0)))
        self._compact = False
        left.bind("<Configure>", self._fit_left)
        inner.bind("<Configure>", lambda e: self.after_idle(self._fit_left), add="+")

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

        self._build_tour_card(qwrap)  # row 2, shown only during the tour
        self.list = ctk.CTkScrollableFrame(qwrap, fg_color="transparent", scrollbar_button_color=CARD2,
                                           scrollbar_button_hover_color=BORDER)
        self.list.grid(row=3, column=0, sticky="nsew", pady=(8, 0))
        self.list.grid_columnconfigure(0, weight=1)
        # Rows fit the list's visible width (the canvas's, which doesn't depend on the rows themselves).
        self.list._parent_canvas.bind("<Configure>", lambda e: [r.fit(e.width) for r in list(self.rows.values())],
                                      add="+")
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

    def _fit_left(self, _event=None):
        """Shrink the preview picture when the window is short, so Add to queue always stays in view.
        Room for the picture = the panel's height minus what everything else in it asks for."""
        scale = ctk.ScalingTracker.get_widget_scaling(self)
        inner = self.preview_box.master
        shown = self.preview_box.winfo_manager() == "pack"
        others = (inner.winfo_reqheight() - (self.preview_box.winfo_reqheight() + round(14 * scale)
                                              if shown else 0)) / scale
        room = self.left.winfo_height() / scale - 36 - others - 16 - 14  # panel padding, air, picture gap
        # The picture keeps the panel's full width and gets shorter (cropped, like the mockup) when space is
        # tight; only below a 2.6:1 strip does it get narrower too.
        compact = room < 120 if not self._compact else room < 120 + COMPACT_SAVES
        if compact != self._compact:  # a short window: tighter spacing first, then a smaller picture
            self._compact = compact
            for w, normal, tight in self._gaps:
                w.pack_configure(pady=tight if compact else normal)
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
        size = (min(PREVIEW_W, round(ph * 2.6)), ph)
        if size != self._preview_size:
            self._preview_size = size
            self._blank_img = card_picture(None, size, 10, CARD)
            self._redraw_preview()

    def _redraw_preview(self):
        if self._preview_img is None:
            self.thumb.configure(image=self._blank_img)
            return
        if self._thumb_ref is not None:
            self._old_thumbs = (self._old_thumbs + [self._thumb_ref])[-3:]
        self._thumb_ref = card_picture(self._preview_img, self._preview_size, 10, CARD, self._preview_dur)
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
        self._persist()

    def _pick_res(self, key):
        """A resolution from the video's list: keep the format family if that resolution has it."""
        options = self.versions.get(key) or []
        fam = self.pick["family"] if self.pick else None
        same = [v for v in options if v["family"] == fam]
        self._pick_version((same or options)[0])

    def _pick_version(self, v):
        self.pick = v
        self._paint_options()
        if self.info and not self.info.get("problem"):
            size = f"  ·  about {engine.fmt_size(v['size'])}" if v.get("size") else ""
            self._set_state(f"Ready to download{size}", GREEN)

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
            self.fmt_field.set_enabled(len(self.versions.get(res_key(self.pick), [])) > 1)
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

    def _set_tab(self, name):
        self.tab = name
        for n, b in self.tab_btns.items():
            on = n == name
            b.configure(text_color=ACCENT if on else TEXT, font=font(16, "bold") if on else font(16))
            self.tab_lines[n].configure(fg_color=ACCENT if on else "transparent")
        self._refresh_tabs()

    def _refresh_tabs(self):
        """Counts on the tabs, and only the rows the chosen tab is about. Also saves the list soon."""
        self._queue_changed()
        counts = {n: sum(1 for r in self.rows.values() if s is None or r.status in s) for n, s in TABS.items()}
        for n, b in self.tab_btns.items():
            b.configure(text=f"{n} {counts[n]}" if counts[n] else n)
        want = TABS[self.tab]
        for r in self.rows.values():
            if want is None or r.status in want:
                r.grid()
            else:
                r.grid_remove()
        if self._tour_step is not None and not self.rows:
            return
        if counts[self.tab]:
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
        self.sub_var.set(bool(s.get("subtitles", False)))
        langs = s.get("sub_langs")
        if isinstance(langs, list) and any(c in engine.SUB_LANGS for c in langs):
            for c, v in self.sub_lang_vars.items():
                v.set(c in langs)
        if s.get("cookies") in engine.COOKIE_BROWSERS:
            self.ck_var.set(s["cookies"])
        self.dir_field.set(short_path(self.dir_var.get()))
        self._mode_changed()

    def _collect_options(self, use_versions: bool = False) -> Options:
        o = self._collect_base()
        if use_versions and self.versions and self.pick and o.mode == "video":
            v = self.pick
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
            **{k: self.settings[k] for k in ("tour_seen", "last_version_seen") if k in self.settings},
        })

    def _busy_rows(self) -> list:
        return [r for r in self.rows.values() if r.status in BUSY and not r.job.cancel.is_set()]

    def _paused_rows(self) -> list:
        return [r for r in self.rows.values() if r.status == "paused"]

    def _on_close(self):
        if self._closing:
            return
        dlg = getattr(self, "_quit_dialog", None)
        if dlg is not None and dlg.winfo_exists():
            raise_window(dlg)
            return
        running = sum(1 for r in self._busy_rows() if r.status != "queued")
        if running:
            body = (f"{running} download{'s are' if running > 1 else ' is'} still running. If you quit now, "
                    f"{'they are' if running > 1 else 'it is'} paused, and you can resume when you open "
                    "YT Downloader again. Your list and the downloads waiting in it are kept.")
            self._quit_dialog = ConfirmDialog(self, "Quit while downloading?", body, "Keep downloading",
                                              "Quit", on_confirm=self._quit_now)
            return
        self._quit_now()

    def _quit_now(self):
        """Running downloads are paused (their unfinished files kept for next time); one that was merging
        or converting is stopped, cleaned up and waits in the queue to start again. Then the list is saved."""
        self._closing = True
        for t in self._stopping:
            t.join(20)
        try:
            self._poll_once()  # what the downloads reported in the last moment, "done" above all
        except Exception:  # noqa: BLE001 - nothing may stop Quit
            LOG.error("last events failed:\n%s", traceback.format_exc())
        for jid, proc in list(self.active.items()):
            row = self.rows.get(jid)
            if row is None or row.job.cancel.is_set():  # cancelled a moment ago: it stays cancelled
                proc.stop()
                end = time.monotonic() + engine.CLEANUP_WAIT + 2
                while jid in self.active and time.monotonic() < end:  # its thread removes the files
                    time.sleep(0.02)
                LOG.info("quit just after job #%d was cancelled", jid)
            elif row.status == "processing":
                proc.stop()
                removed = proc.cleanup()
                row.status = "queued"
                LOG.info("quit while job #%d was finishing: stopped, removed %d file(s), queued again", jid,
                         len(removed))
            else:
                proc.cleaned = True  # the worker thread must not remove its files while we quit
                proc.stop(pause=True)
                self.paused[jid] = proc
                row.status = "queued" if row.status == "fetching" else "paused"
                LOG.info("quit during job #%d: paused, unfinished files kept", jid)
        for row in self.rows.values():
            if row.job.cancel.is_set() and row.status in BUSY:
                row.status, row.detail_text = "cancelled", "Cancelled"
        self._kill_probes(wait=True)
        self._save_queue()
        self._persist()
        self.destroy()
        os._exit(0)  # the worker threads are stopped; don't wait for them

    # ------------------------------------------------------------ events --- #
    def _mode_changed(self):
        self._paint_modes()
        self._paint_options()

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
        # Auto-fill the box if a YouTube or TikTok link is waiting on the clipboard.
        if event.widget is not self or self._url_text().strip():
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
        self.p_state.configure(text=text, text_color=color)
        if text:
            self.state_row.pack(fill="x", pady=(8, 0), before=self._state_anchor)
        else:
            self.state_row.pack_forget()

    # ----------------------------------------------------------- preview --- #
    def _schedule_fetch(self):
        if self._debounce:
            self.after_cancel(self._debounce)
        self._debounce = self.after(550, self._start_fetch)

    def _schedule_fetch_now(self):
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
        sdr = [k for k in fits if not self.versions[k][0]["hdr"]] or fits or list(self.versions)
        opts = self.versions[sdr[0]]
        pick = next((v for v in opts if h264 and v["family"] == "H.264"), opts[0])
        self._pick_version(pick)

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
        self.last_report = None
        self.info = None
        self.info_url = None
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
        self._debounce = None
        self.fetch_token += 1  # first, so an older lookup that is only just starting gives up by itself
        self._kill_probes()
        url = engine.extract_url(self._url_text())
        if not url:
            self.fetch_token += 1
            if not self._url_text().strip():
                self._reset_preview()
            return
        problem = self._link_problem(url)
        if problem:
            self.fetch_token += 1
            self._reset_preview()
            self._set_state("⚠ " + problem, AMBER)
            return
        self.fetch_token += 1
        token = self.fetch_token
        try:
            self._reset_preview("Looking up video…")
            self._set_state("Fetching details…", ACCENT)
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
                img = None
                if info.get("thumbnail"):
                    try:
                        img = engine.prepare_thumbnail(engine.fetch_thumbnail(info["thumbnail"]), size=(384, 216))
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

    @staticmethod
    def _link_problem(url) -> Optional[str]:
        """Links turned away before any lookup: a whole playlist (switched off), a TikTok profile or photo."""
        if not PLAYLISTS and engine.is_playlist_link(url):
            return NO_PLAYLISTS
        return engine.tiktok_link_problem(url)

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
        self.info, self.info_url = info, url
        self.last_report = info
        self.title_var.set(info["title"])
        # Your own file name: for one video only (a playlist keeps each video's title).
        self.title_entry.configure(state="disabled" if info.get("is_playlist") else "normal")
        self._preview_img = img
        self._preview_dur = None if info.get("is_playlist") else info.get("duration")
        if img is not None or self._preview_dur:
            try:
                self._redraw_preview()
            except Exception:  # noqa: BLE001
                LOG.error("preview picture failed:\n%s", traceback.format_exc())
        else:
            self.thumb.configure(text="No preview picture")
        an = info.get("analysis")
        if an and an["versions"]:
            self._apply_versions(an["versions"])
        if info.get("is_playlist") and not PLAYLISTS:
            self._set_state("⚠ " + engine.MANY_VIDEOS, AMBER)  # a link that turned out to be a list (playlists are off)
        elif info.get("problem"):
            self._set_state("⚠ " + info["problem"], AMBER)
        elif info.get("is_playlist"):
            self._set_state(f"Playlist · {info['count']} videos — ready to download", GREEN)
        elif not (an and an["versions"]):
            self._set_state("Ready to download", GREEN)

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
            self._set_state("Paste a valid link first.", RED)
            self.url_entry.focus_set()
            return
        problem = self._link_problem(url)
        known = bool(self.info and self.info_url == url)
        if not problem and known and self.info.get("is_playlist") and not PLAYLISTS:
            problem = engine.MANY_VIDEOS
        if problem:
            self._set_state("⚠ " + problem, AMBER)
            return
        opts = self._collect_options(use_versions=known)
        if known and self.info.get("is_playlist"):
            opts.playlist = True  # a playlist link (youtube.com/playlist?list=…) is always a playlist
        title = self.info["title"] if known else ""
        typed = self.title_var.get().strip() if known and not self.info.get("is_playlist") else ""
        if typed and typed != title and engine.safe_title(typed):
            opts.title = title = engine.safe_title(typed)  # before the check below: it names the file
        same = self._same_in_list(url, opts)
        if same is not None:
            self._set_state(self._already(opts, same), AMBER)
            return
        self._persist()
        thumb, dur = (self._preview_img, self._preview_dur) if known else (None, None)
        size = ""
        if known and self.pick and opts.mode == "video" and self.pick.get("size"):
            size = "~" + engine.fmt_size(self.pick["size"])
        self._enqueue(Job(self.next_id, url, opts, title=title, cancel=threading.Event()),
                      thumb=thumb, duration=dur, size=size)
        self.fetch_token += 1  # a lookup still running must not refill the cleared preview
        self._kill_probes()
        self._set_url_text("")
        self._last_text = ""
        self._reset_preview()
        self._set_state("Added to the queue ✓", GREEN)

    def _same_in_list(self, url, opts):
        """The status of a row that would write the same file(s), if it is waiting, running or paused: two
        such downloads at once would write into each other's unfinished files."""
        def sig(o):
            # Sound in any format or bitrate is made from the same downloaded file.
            what = () if o.mode == "audio" else (o.format_id or o.quality, o.codec if not o.format_id else "")
            return (o.mode, what, o.playlist, o.title.lower(), os.path.normcase(os.path.abspath(o.out_dir or ".")))
        for r in self.rows.values():
            if r.job.url == url and sig(r.job.opts) == sig(opts) and (r.status in BUSY or r.status == "paused"):
                return {"queued": "waiting", "paused": "paused"}.get(r.status, "downloading")
        return None

    @staticmethod
    def _already(opts, status) -> str:
        if opts.mode == "audio":
            return f"This video's audio is already in the list ({status}). Add it again once that one is finished."
        return f"That download is already in the list ({status})."

    def _enqueue(self, job: Job, thumb=None, duration=None, size="", start=True, key=None):
        self.next_id = max(self.next_id, job.id) + 1
        self.empty.grid_remove()
        if self._tour_step is None:
            self.list.grid()  # hidden during the tour while empty
        row = Row(self.list, job, self._cancel_row, self._retry_row, on_pause=self._pause_row,
                  on_remove=self._remove_row, thumb=thumb, duration=duration, size=size)
        if key and all(c in "0123456789abcdef" for c in key):
            row.key = key
        row.order = self._next_grid_row()
        row.grid(row=row.order, column=0, sticky="ew", padx=(0, 8))
        self.rows[job.id] = row
        row.fit(self.list._parent_canvas.winfo_width())
        self._refresh_tabs()
        if start:
            self.jobq.put(job)
        return row

    def _next_grid_row(self) -> int:
        # newest on top: use a decreasing row index
        self._grid_counter = getattr(self, "_grid_counter", 1000) - 1
        return self._grid_counter

    def _cancel_row(self, row: Row):
        row.job.cancel.set()
        if row.status == "queued":
            row.update_state(status="cancelled", detail="Cancelled")
            # It may have started a moment ago, before the row heard of it; if not, a resumed download still
            # has the unfinished files of its paused run.
            proc = self.active.get(row.job.id)
            if proc is not None:
                self._stop_in_background(proc.stop)
            elif row.job.files:
                self._stop_in_background(engine.JobProcess(row.job).cleanup)
        elif row.status == "paused":
            proc = self.paused.pop(row.job.id, None)
            row.update_state(status="cancelled", detail="Cancelled")
            if proc is not None:
                self._stop_in_background(proc.cleanup)  # its unfinished files
        else:
            proc = self.active.get(row.job.id)
            if proc is not None:
                row.update_state(detail="Stopping…")
                self._stop_in_background(proc.stop)
        self._refresh_tabs()

    def _stop_in_background(self, work):
        t = threading.Thread(target=work, daemon=True)
        self._stopping = [x for x in self._stopping if x.is_alive()] + [t]
        t.start()

    def _pause_row(self, row: Row):
        """Stop the download but keep its unfinished files; Resume runs the same job again and yt-dlp
        continues from them."""
        proc = self.active.get(row.job.id)
        if proc is not None and row.status == "downloading":
            row.speed.configure(text="Pausing…")
            threading.Thread(target=lambda: proc.stop(pause=True), daemon=True).start()

    def _retry_row(self, row: Row, resume: bool = False):
        old = row.job
        if resume:  # same row, same place: continue the paused download
            proc = self.paused.pop(old.id, None)
            opts = dataclasses.replace(old.opts, resumed=True)
            job = Job(self.next_id, old.url, opts, title=old.title, cancel=threading.Event(),
                      files=list(proc.files) if proc is not None else [])  # so Cancel can still remove them
            self.next_id += 1
            self.rows.pop(old.id, None)
            row.job = job
            self.rows[job.id] = row
            row.update_state(status="queued", detail="Waiting in queue…")
            row.bar.set(0)
            self._refresh_tabs()
            self.jobq.put(job)
            return
        same = self._same_in_list(old.url, old.opts)
        if same is not None:  # added again in the meantime
            self._set_state(self._already(old.opts, same), AMBER)
            return
        row.destroy()
        self.rows.pop(old.id, None)
        self._enqueue(Job(self.next_id, old.url, old.opts, title=old.title, cancel=threading.Event()),
                      thumb=row.thumb_img, duration=row.duration, size=row.size)

    def _remove_row(self, row: Row):
        if row.status in BUSY or row.status == "paused":
            return
        self.rows.pop(row.job.id, None)
        row.destroy()
        self._refresh_tabs()

    def _clear_finished(self):
        for jid in [i for i, r in self.rows.items() if r.status in ("done", "error", "cancelled")]:
            self.rows.pop(jid).destroy()
        self._refresh_tabs()

    # ------------------------------------------------ remembered list --- #
    def _queue_changed(self):
        if getattr(self, "_queue_save", None) is None and not self._closing and getattr(self, "_restored", False):
            self._queue_save = self.after(800, self._save_queue)

    def _save_queue(self):
        """Write the Downloads list to queue.json (temporary file, then swapped in), oldest first."""
        self._queue_save = None
        rows = sorted(self.rows.values(), key=lambda r: -r.order)[-QUEUE_MAX:]
        keep, out = set(), []
        for r in rows:
            status = r.status
            if status in ("fetching", "downloading", "processing"):
                status = "queued"  # only while quitting can a running one get here; _quit_now sets the rest
            # Unfinished files: of a paused run, one going on now, or one that waits to be resumed.
            proc = self.paused.get(r.job.id) or self.active.get(r.job.id)
            files = (proc.files if proc else r.job.files) if status in ("paused", "queued") else []
            entry = {"key": r.key, "url": r.job.url, "title": r.job.title, "opts": dataclasses.asdict(r.job.opts),
                     "status": status, "progress": round(r.bar.get(), 4), "size": r.size, "detail": r.detail_text,
                     "filepath": r.filepath, "duration": r.duration,
                     "files": list(files),
                     "stage": proc.stage if (status == "paused" and proc) else None}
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
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "rows": out}, f, indent=1)
            os.replace(tmp, QUEUE_PATH)
        except Exception:  # noqa: BLE001
            LOG.warning("download list could not be saved:\n%s", traceback.format_exc())
        try:  # pictures of rows no longer in the list
            for name in os.listdir(THUMB_DIR):
                if name.endswith(".jpg") and name not in keep:
                    os.remove(os.path.join(THUMB_DIR, name))
        except OSError:
            pass

    @staticmethod
    def _set_queue_aside():
        try:
            os.replace(QUEUE_PATH, QUEUE_PATH + ".bad")
        except OSError:
            pass

    def _restore_queue(self):
        """Bring back the list from the last time: finished, failed and paused rows as they were, waiting
        ones back in the queue (they start by themselves)."""
        try:
            with open(QUEUE_PATH, encoding="utf-8") as f:
                data = json.load(f)
            entries = data.get("rows") or []
            if not isinstance(entries, list):
                raise ValueError("no list of downloads in it")
        except FileNotFoundError:
            entries = []
        except Exception:  # noqa: BLE001 - a damaged file: start with an empty list, keep the file
            LOG.warning("download list could not be read; set aside as queue.json.bad:\n%s",
                        traceback.format_exc())
            self._set_queue_aside()
            entries = []
        fields = set(Options.__dataclass_fields__)
        for e in entries[-QUEUE_MAX:]:
            try:
                opts = Options(**{k: v for k, v in (e.get("opts") or {}).items() if k in fields})
                if not e.get("url"):
                    continue
                status = e.get("status") if e.get("status") in ("queued", "paused", "done", "error",
                                                                "cancelled") else "queued"
                img = None
                if e.get("thumb"):
                    try:
                        img = Image.open(os.path.join(THUMB_DIR, os.path.basename(e["thumb"])))
                        img.load()
                    except Exception:  # noqa: BLE001 - picture gone: the row shows a dark box
                        img = None
                job = Job(self.next_id, e["url"], opts, title=e.get("title") or "", cancel=threading.Event(),
                          files=[f for f in e.get("files") or [] if isinstance(f, str)])
                row = self._enqueue(job, thumb=img, duration=e.get("duration"), size=e.get("size") or "",
                                    start=status == "queued", key=e.get("key"))
                if status == "queued":
                    continue
                row.update_state(status=status, detail=e.get("detail") or "", filepath=e.get("filepath"),
                                 progress=float(e.get("progress") or 0))
                if status == "paused":
                    proc = engine.JobProcess(job)
                    proc.stage = e.get("stage")
                    proc.paused = True
                    self.paused[job.id] = proc
            except Exception:  # noqa: BLE001 - one bad entry never loses the rest
                LOG.warning("a saved download could not be restored:\n%s", traceback.format_exc())
        self._restored = True
        if entries:
            LOG.info("restored %d download(s) from the last time", len(entries))
        self._refresh_tabs()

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
            if job.cancel.is_set():
                self.events.put(("job", job.id, {"status": "cancelled", "detail": "Cancelled"}))
                continue
            LOG.info("job #%d start: %s (%s, format=%s%s)", job.id, job.url, job.opts.mode,
                     job.opts.format_id or job.opts.quality, ", resumed" if job.opts.resumed else "")

            def emit(_id=job.id, **k):
                for m in dict.fromkeys(k.pop("problems", None) or []):
                    LOG.warning("job #%d yt-dlp: %s", _id, m[:400])
                if k.get("status") in ("done", "error", "cancelled", "paused"):
                    LOG.info("job #%d %s: %s", _id, k["status"], k.get("detail"))
                self.events.put(("job", _id, k))

            proc = engine.JobProcess(job)
            self.active[job.id] = proc
            try:
                proc.run(emit)
            except Exception as e:  # noqa: BLE001 - this thread must live on for the next download
                LOG.error("job #%d failed:\n%s", job.id, traceback.format_exc())
                emit(status="error", detail=f"The download couldn't start ({e}).")
            finally:
                self.active.pop(job.id, None)
                if proc.paused and not proc.cleaned:
                    self.paused[job.id] = proc  # its unfinished files, for Cancel or Quit to remove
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
                elif kind == "row_pic":
                    _, jid, img = ev
                    row = self.rows.get(jid)
                    if row is not None and row.winfo_exists():
                        row.set_picture(img)
                        self._queue_changed()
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
        if busy or self.active:
            ConfirmDialog(self, "Update while downloading?",
                          "Running downloads are paused, and you can resume them when YT Downloader opens again by "
                          "itself in about a minute. Your list and the downloads waiting in it are kept.",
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
        if self.active or self._busy_rows():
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
                      fg_color=ACCENT, hover_color=ACCENT_HOVER, text_color=ON_ACCENT,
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
