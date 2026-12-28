"""Checks of the window's own logic (app.py): the queue, the remembered list, settings, lookups.

    .venv\\Scripts\\python.exe tests\\check_app.py                        all checks (no internet)
    .venv\\Scripts\\python.exe tests\\check_app.py --only quit_and_reopen  one check
    --app <folder>                                                     another copy of the app (e.g. an older one)

Each check runs the real App in a process of its own, with its own settings folder. Its window opens behind
all others without the keyboard (YTDL_TEST_BEHIND). Downloads and lookups are stand-ins: nothing goes online.
A check with several steps starts the app once per step, on the same folder, like closing and reopening it.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
CHECKS: dict = {}  # name -> its steps

URL = "https://youtu.be/k3Lr9Q2vX0M"


def check(*steps):
    CHECKS[steps[0].__name__] = steps
    return steps[0]


# --------------------------------------------------------------------------- #
# Inside: one step of one check
# --------------------------------------------------------------------------- #
class Held:
    """Stand-in for engine.JobProcess: "downloads" until it is stopped or let go."""
    runs: list = []  # jobs in the order they started
    now = most = 0
    lock = threading.Lock()
    status = "downloading"

    def __init__(self, job):
        self.job, self.files, self.stage = job, list(getattr(job, "files", [])), None
        self.paused = self.cleaned = self.stopped = False
        self.finished = None
        self.go = threading.Event()

    def run(self, emit):
        with Held.lock:
            Held.runs.append(self)
            Held.now += 1
            Held.most = max(Held.most, Held.now)
        emit(status=Held.status, progress=0.4, detail="x")
        self.go.wait(30)
        with Held.lock:
            Held.now -= 1
        how = "done" if self.finished or not self.stopped else "paused" if self.paused else "cancelled"
        emit(**{"status": how, "detail": how.title(), **(self.finished or {})})

    def stop(self, pause=False):
        self.paused, self.stopped = pause, True
        self.go.set()

    def cleanup(self):
        self.cleaned = True
        return []


def run(title):
    """The latest stand-in download with this title."""
    return next(r for r in reversed(Held.runs) if r.job.title == title)


class T:
    """What a step works with: the app, its data folder and a few shortcuts."""

    def __init__(self, data):
        import engine
        self.data, self.engine, self.a = data, engine, None

    def path(self, name):
        return os.path.join(self.data, name)

    def read(self, name):
        with open(self.path(name), encoding="utf-8") as f:
            return json.load(f)

    def write(self, name, value):
        with open(self.path(name), "w", encoding="utf-8") as f:
            f.write(value if isinstance(value, str) else json.dumps(value))

    def start(self):
        import app
        if not os.path.exists(self.path("settings.json")):  # no tour, no What's new
            self.write("settings.json", {"version": 1, "tour_seen": True, "last_version_seen": "999.0.0"})
        self.app, self.a = app, app.App()
        self.a.unbind("<FocusIn>")  # don't pick up whatever link is on the real clipboard
        self.a._last_text = self.a._url_text()
        return self.a

    def settle(self, sec=0.4):
        end = time.time() + sec
        while time.time() < end:
            self.a.update()
            time.sleep(0.02)

    def wait(self, what, true, sec=15):
        end = time.time() + sec
        while not true():
            assert time.time() < end, f"waited {sec} s: {what}; rows: {self.rows()}"
            self.settle(0.05)

    def add(self, title, files=()):
        job = self.engine.Job(self.a.next_id, URL + title, self.engine.Options(out_dir=self.data), title=title,
                              cancel=threading.Event())
        job.files = list(files)
        return self.a._enqueue(job)

    def rows(self):
        return {r.job.title: r.status for r in self.a.rows.values()}

    def row(self, title):
        return next(r for r in self.a.rows.values() if r.job.title == title)


def info(*heights):
    versions = [{"label": f"{h}p", "vid": str(h), "aid": "140", "height": h, "fps": 30,
                 "family": "H.264" if h <= 1080 else "VP9", "hdr": "", "size": 1e6,
                 "merge": "mp4" if h <= 1080 else None} for h in heights]
    return {"title": "The video's title", "uploader": "u", "duration": 10, "is_playlist": False, "count": 1,
            "problem": None, "warnings": [], "table": "", "analysis": {
                "versions": versions, "max_height": max(heights), "audio_kbps": 128, "families": []}}


def pasted(t, url=URL, **k):
    """A video that was just looked up."""
    t.a._set_url_text(url)
    t.a._last_text = url  # no lookup
    t.a._show_info(url, {**info(1080), "duration": 600, **k}, None)


@check
def part_of_a_video(t):
    """What is chosen on the timeline is what the download gets; the next video starts whole again."""
    t.engine.JobProcess = Held
    a = t.start()
    assert not a._parts_possible()
    a._set_part_mode(True)
    assert not a.part_on, "a part of nothing"
    pasted(t)
    a._set_part_mode(True)
    a._download()  # both ends untouched: an ordinary download
    t.settle(0.2)
    assert Held.runs[0].job.opts.parts == [] and a.part_on and a.parts == [[0, 600]]

    # Typed, and the button pressed without leaving the box (buttons don't take the keyboard)
    a.time_vars["in"].set("4:12")
    a.time_vars["out"].set("6:37")
    a._download()
    t.wait("the second download", lambda: len(Held.runs) == 2)
    job = Held.runs[1].job
    assert job.opts.parts == [[252, 397]], job.opts.parts
    row = a.rows[job.id]
    assert "4:12 to 6:37" in t.app.describe_options(job.opts)

    # The same part again is refused; another part of the same video isn't
    assert a.part_on and a.parts == [[252, 397]]
    n = len(a.rows)
    a._download()
    assert len(a.rows) == n, "the same part was added twice"
    a.time_vars["out"].set("6:75")
    a._download()
    assert len(a.rows) == n and a.parts == [[252, 397]] and "Type a time" in a.p_state.cget("text")
    a.time_vars["out"].set("6:40")
    a._download()
    assert len(a.rows) == n + 1
    pasted(t, URL + "2")
    assert not a.part_on and a.parts == [], "the next video starts whole"

    t.wait("it to run", lambda: row.status == "downloading")
    a._pause_row(row)  # can't be paused: nothing happens
    t.settle(0.3)
    assert row.status == "downloading" and not Held.runs[1].paused
    row._act()
    assert job.cancel.is_set(), "its button cancels"
    for link in ({"is_playlist": True}, {"live": True}, {"duration": None}):
        pasted(t, **link)
        assert not a._parts_possible(), link


@check
def added_stays(t):
    """After Add to queue the video and all its settings stay. Only a newly copied link takes their place, and not
    while something was changed since."""
    t.engine.JobProcess = Held
    a = t.start()
    looked_up, clip = [], [""]
    a._schedule_fetch = lambda: looked_up.append(a._url_text())
    a.clipboard_get = lambda: clip[0]

    class Focus:
        widget = a
    pasted(t)
    a.title_var.set("My name")
    a._set_part_mode(True)
    a.time_vars["in"].set("1:00"), a.time_vars["out"].set("2:00")
    a._take_times()

    def left():
        return (a._url_text(), a.title_var.get(), a.info, a.info_url, a.pick, a.versions, a.part_on, str(a.parts),
                a.q_var.get(), a._preview_dur)
    before = left()
    a._download()
    a._download()  # a double click
    t.settle(0.4)
    assert left() == before and a.part_on, (before, left())
    assert len(a.rows) == 1 and "Added" in a.p_state.cget("text"), (t.rows(), a.p_state.cget("text"))
    a._on_focus(Focus)  # nothing new was copied
    assert left() == before

    a.time_vars["out"].set("3:00")  # another part is being chosen
    clip[0] = "https://www.youtube.com/watch?v=otherother1"
    a._on_focus(Focus)
    assert a._url_text() == URL, "a copied link took the place of an unfinished choice"
    a._download()
    assert len(a.rows) == 2 and a.parts == [[60, 180]]
    a._on_focus(Focus)
    t.settle(0.3)
    assert a._url_text() == clip[0] and looked_up == [clip[0]], (a._url_text(), looked_up)
    clip[0] = "https://www.youtube.com/watch?v=otherother2"
    a._on_focus(Focus)
    assert a._url_text().endswith("other1"), "a link that wasn't added yet was replaced"


@check
def added_before_it_was_read(t):
    """Added while its details are still being read: they still appear."""
    t.engine.JobProcess = Held
    a = t.start()
    go = threading.Event()

    def probe(*_):
        go.wait(20)
        return {**info(1080), "duration": 600}
    a._probe = probe
    a._set_url_text(URL)
    t.settle(1.2)
    a._download()
    assert len(a.rows) == 1
    go.set()
    t.wait("the details", lambda: a.info is not None)
    assert a.info_url == URL == a._url_text()
    assert a._added == a._choice(), "its own title counts as a change by hand"
    a._added_at = 0
    a._download()
    assert len(a.rows) == 1, "added again as its exact version: both would write the same files"
    a._show_info(URL, {**info(1080, 720), "duration": 600}, None)
    a._pick_version(next(vs[0] for vs in a.versions.values() if vs[0]["height"] == 720))
    assert a._added != a._choice(), "another resolution is a change"
    a._download()
    assert len(a.rows) == 2, a.p_state.cget("text")
    a._set_part_mode(True)
    a.time_vars["out"].set("1:00")
    a._set_mode("Audio")
    for kind in ("mp3", "wav"):
        a.af_var.set(kind)
        a._download()
    assert len(a.rows) == 4, "the same part as MP3 and as WAV are two files"


@check
def nothing_that_small(t):
    """No version as small as the chosen resolution: the smallest there is, SDR before HDR."""
    a = t.start()
    a.std_q = "360p"
    a.q_var.set("360p")
    analysis = info(1080, 720, 576)["analysis"]
    pasted(t, analysis=analysis)
    assert t.app.res_key(a.pick) == "576p", t.app.res_key(a.pick)
    analysis["versions"].insert(2, {**analysis["versions"][2], "hdr": "HDR", "vid": "h", "family": "VP9"})
    pasted(t, URL + "2", analysis=analysis)
    assert t.app.res_key(a.pick) == "576p", t.app.res_key(a.pick)


@check
def part_editing(t):
    a = t.start()
    pasted(t)
    a._set_part_mode(True)
    T = a.timeline
    a._part_add()
    assert a.parts == [[0, 600]] and "No room" in a.p_state.cget("text"), "no room for another part"

    def typed(**k):
        for which, text in k.items():
            a.time_vars[{"start": "in", "end": "out"}[which]].set(text)
            a._time_typed({"start": "in", "end": "out"}[which])
        return a.parts
    assert typed(start="1:00", end="2:00") == [[60, 120]]
    assert typed(start="5:00") == [[300, 360]], "a start after the end takes the whole part along"
    assert typed(end="1:00") == [[0, 60]], "and an end before the start"
    assert typed(end="99:00") == [[0, 600]], "never past the end of the video"
    assert typed(start="5:00", end="5:00.5") == [[300, 301]], "too short: the shortest part, not another one"
    assert typed(start="5:00.5") == [[300.5, 301.5]], "the same from the other side"
    assert typed(start="0:00", end="10:00") == [[0, 600]]
    assert t.app.parts_mod.is_whole(a.parts, 600) and not t.app.parts_mod.is_whole([[0.04, 600]], 600)
    assert typed(start="1:00", end="2:00") == [[60, 120]]
    a._part_add()
    assert len(a.parts) == 2 and T.active == 1 and a.parts[0] == [60, 120], a.parts
    second = list(a.parts[1])
    assert second[0] >= 120 and second[1] <= 600
    typed(start="0:10")  # into the first part: stops at its end
    assert a.parts == [[60, 120], [120, second[1]]], a.parts
    typed(start="3:00", end="4:00")
    # typed into part 2, then a press on part 1: the typed time belongs to part 2
    t.settle(0.3)
    a.time_vars["out"].set("4:30")
    T.event_generate("<Button-1>", x=T._x(90), y=20)
    T.event_generate("<ButtonRelease-1>", x=T._x(90), y=20)
    assert a.parts == [[60, 120], [180, 270]] and T.active == 0, (a.parts, T.active)
    # keys: the start grip, a second and a tenth at a time, never past the end grip
    T.choose("in")
    T.nudge(1), T.nudge(-0.1)
    assert a.parts[0] == [60.9, 120], a.parts
    for _ in range(80):
        T.nudge(1)
    assert a.parts[0] == [119, 120], a.parts
    T.choose("out")
    for _ in range(100):
        T.nudge(1)
    assert a.parts[0] == [119, 180], "runs into the next part, not over it"
    # dragging the middle moves the part whole
    a._part_remove()
    assert a.parts == [[180, 270]] and T.active == 0
    x = T._x(225)
    T.event_generate("<Button-1>", x=x, y=20)
    T.event_generate("<B1-Motion>", x=x + 5000, y=20)
    T.event_generate("<ButtonRelease-1>", x=x + 5000, y=20)
    assert a.parts == [[510, 600]], a.parts
    for _ in range(20):
        a._part_add()
    assert len(a.parts) == t.app.parts_mod.MAX_PARTS and "the most" in a.p_state.cget("text")
    assert a.parts == t.app.parts_mod.clean(a.parts, 600), "in order, not overlapping"


@check
def part_short_neighbours(t):
    """Short parts so close together that the chosen one covers the others can still all be reached."""
    a = t.start()
    pasted(t, duration=3600)
    a._set_part_mode(True)
    T = a.timeline
    a.parts[:] = [[100, 101], [102, 103], [104, 105]]
    T.choose("out"), T.choose("in", 0)
    t.settle(0.3)
    seen = set()
    for _ in range(6):
        x = T._x(102)
        T.event_generate("<Button-1>", x=x, y=20)
        T.event_generate("<ButtonRelease-1>", x=x, y=20)
        seen.add(T.active)
    assert seen == {0, 1, 2}, seen
    assert a.parts == [[100, 101], [102, 103], [104, 105]], a.parts
    T.choose("out"), T.choose("in", 0)
    way = []
    while T._tab("in", "out") == "break":
        way.append((T.active, T.handle))
    assert way == [(0, "out"), (1, "in"), (1, "out"), (2, "in"), (2, "out")], way
    a._paint_parts()
    for b in (a.part_btns[False], a.part_btns[True], a.part_add, a.part_del):
        assert int(t.app.tk.Frame.cget(b, "takefocus")) == 1, "reached with Tab"
    a.part_btns[False].invoke()
    assert not a.part_on


@check
def part_then_another_link(t):
    """Enter right after pasting another link: nothing is added until that link was read."""
    t.engine.JobProcess = Held
    a = t.start()
    go = threading.Event()

    def probe(*_):
        go.wait(20)
        return {**info(1080), "duration": 600}
    a._probe = probe
    pasted(t)
    a._set_part_mode(True)
    a.time_vars["out"].set("1:00")
    a._set_url_text(URL + "b")
    for _ in range(3):  # pressed again while it is being read
        a._download()
        t.settle(0.3)
        assert not a.rows and "new link" in a.p_state.cget("text"), (t.rows(), a.p_state.cget("text"))
    go.set()
    t.wait("the new link's own timeline", lambda: a.part_on)
    assert a.info_url == URL + "b" and a.parts == [[0, 600]], (a.info_url, a.parts)

    def broken(*_):
        raise t.app._LookupFailed("no")
    a._probe = broken
    a._set_url_text(URL + "c")
    a._download()
    t.wait("the failed lookup", lambda: a.p_state.cget("text") == "no")
    a._download()  # as before: a link that can't be read may still be tried whole
    t.wait("it to be added", lambda: a.rows)


@check
def read_again_keeps_choices(t):
    """Another browser sign-in reads the same video again: the parts, the title and the version stay, and Add to
    queue waits instead of taking the whole video."""
    t.engine.JobProcess = Held
    a = t.start()
    go = threading.Event()
    answer = {**info(1080, 720), "duration": 600}

    def probe(*_):
        go.wait(20)
        return dict(answer)
    a._probe = probe
    pasted(t, **answer)
    a.title_var.set("My name")
    a._pick_version(next(vs[0] for vs in a.versions.values() if vs[0]["height"] == 720))
    a._set_part_mode(True)
    a.time_vars["in"].set("1:00"), a.time_vars["out"].set("2:00")
    a._take_times()
    a.ck_var.set("firefox")
    a._signin_changed()
    t.settle(0.5)
    a._download()
    t.settle(0.3)
    assert not a.rows, "added while the video was being read again: " + str([r.job.opts.parts for r in a.rows.values()])
    go.set()
    t.wait("the video read again", lambda: "selected" in a.p_state.cget("text"))
    kept = (a.title_var.get(), a.part_on, a.parts, a.pick["height"])
    assert kept == ("My name", True, [[60, 120]], 720), kept
    a._download()
    o = next(iter(a.rows.values())).job.opts
    assert (o.title, o.parts, o.height, o.cookies) == ("My name", [[60, 120]], 720, "firefox"), o

    answer["duration"] = 90  # a shorter video this time: the part is cut to it, and that is said
    a._signin_changed()
    t.wait("the new length", lambda: a.info["duration"] == 90)
    t.settle(0.2)
    assert a.part_on and a.parts == [[60, 90]], a.parts
    assert "length changed" in a.p_state.cget("text"), a.p_state.cget("text")

    def broken(*_):
        raise t.app._LookupFailed("no")
    a._probe = broken
    a._signin_changed()
    t.wait("the failed lookup", lambda: a.p_state.cget("text") == "no")
    assert a.part_on and a.parts == [[60, 90]] and a.title_var.get() == "My name", (a.part_on, a.parts)

    go.clear()
    a._probe, old, before = probe, a.info, len(a.rows)
    a._signin_changed()
    t.settle(0.3)
    a._switch_part(False)  # Whole video, chosen by hand while it is read: Add takes it without waiting
    a._download()
    assert len(a.rows) == before + 1, a.p_state.cget("text")
    go.set()
    t.wait("the video read once more", lambda: a.info is not old)
    t.settle(0.2)
    assert not a.part_on, "the timeline came back against the user's choice"


@check
def panel_settles(t):
    """No window height makes the left panel switch back and forth between its two spacings."""
    a = t.start()
    pasted(t)
    for on in (False, True):
        a._set_part_mode(on)
        for h in range(840, 900, 2):
            a.geometry(f"1100x{h}")
            t.settle(0.05)
            seen = []
            for _ in range(5):
                a.update()
                a._fit_left()
                seen.append(a._compact)
            assert len(set(seen[1:])) == 1, f"height {h}, part of it {on}: {seen}"


def fits(width, height, scale):
    """A screen of this size at this Windows scaling (made up: customtkinter's scaling and a work area)."""
    def step(t):
        import ctypes
        import customtkinter as ctk
        import app
        ctk.ScalingTracker.activate_high_dpi_awareness()
        dpi = ctypes.windll.user32.GetDpiForSystem() / 96
        ctk.set_widget_scaling(scale / dpi)
        ctk.set_window_scaling(scale / dpi)
        work = height - round(48 * scale)  # without the taskbar
        app.App._work_area = lambda self: (0, 0, width, work)
        a = t.start()
        t.settle(1.5)
        pasted(t)
        for part in (False, True):
            a._set_part_mode(part)
            t.settle(0.6)
            where = f"{width}x{height} at {scale:.0%}, part of it {part}"
            win = (a.winfo_rootx(), a.winfo_y(), a.winfo_rootx() + a.winfo_width(), a.winfo_rooty() + a.winfo_height())
            assert win[0] >= 0 and win[1] >= 0 and win[2] <= width and win[3] <= work, f"{where}: window {win}"
            b, left = a.dl_btn, a.left
            assert b.winfo_ismapped() and b.winfo_height() >= b.winfo_reqheight() \
                and b.winfo_rooty() + b.winfo_height() <= left.winfo_rooty() + left.winfo_height(), \
                f"{where}: Add to queue is cut off ({b.winfo_height()} of {b.winfo_reqheight()} px)"
        for widget in (a.dir_field, a.time_entries["in"], a.url_box, a.sub_field):  # all of it can be reached
            a._reveal(widget)
            t.settle(0.3)
            view = a.left_view
            top, bottom = widget.winfo_rooty(), widget.winfo_rooty() + widget.winfo_height()
            assert view.winfo_rooty() - 1 <= top and bottom <= view.winfo_rooty() + view.winfo_height() + 1, \
                f"{where}: {widget} stays out of sight ({top}-{bottom})"
        scrolls = a._left_overflow() > 0
        assert bool(a.left_bar.winfo_ismapped()) == scrolls, f"{where}: scrollbar {a.left_bar.winfo_ismapped()}"
        if scrolls:  # the mouse wheel and the scrollbar move it too
            a._scroll_left(0)
            t.settle(0.2)
            a.url_entry._entry.event_generate("<MouseWheel>", delta=-120, x=2, y=2)
            t.settle(0.2)
            assert a._left_top > 0, f"{where}: the wheel didn't scroll"
            a.left_bar.event_generate("<Button-1>", x=1, y=a.left_bar.winfo_height() - 2)
            t.settle(0.2)
            assert a._left_top == a._left_overflow(), f"{where}: a press at the end of the scrollbar"
        print("scrolls" if scrolls else "everything fits", where)
    return step


# The window is wholly on the screen with Add to queue in view, on small and scaled screens too.
CHECKS["window_fits"] = tuple(fits(*s) for s in ((1920, 1080, 1.25), (1920, 1080, 1.5), (1366, 768, 1.0),
                                                 (1366, 768, 1.25), (2560, 1440, 1.5), (1280, 720, 1.0),
                                                 (1920, 1080, 1.0)))


@check
def screenshots_tool(t):
    """tests\\visual.py: --exe works on a copy of the built app, and a screenshot frees what it made in order."""
    import ctypes
    import visual
    built = t.path("built")
    mine = ("settings.json", "queue.json", "YT Downloader.log", os.path.join("thumbs", "a.jpg"))
    program = ("YT Downloader.exe", os.path.join("_internal", "CHANGELOG.md"))
    for name in mine + program:
        os.makedirs(os.path.dirname(os.path.join(built, name)), exist_ok=True)
        with open(os.path.join(built, name), "w") as f:
            f.write("mine")
    copy = visual.copy_built(built)
    try:
        got = sorted(os.path.relpath(os.path.join(d, f), copy) for d, _, files in os.walk(copy) for f in files)
        assert got == sorted(program), got
        assert os.path.samefile(os.path.join(copy, program[0]), os.path.join(built, program[0])), "written twice"
        with open(os.path.join(copy, "settings.json"), "w") as f:
            f.write("the test's")
    finally:
        visual.remove_copy(copy)
    assert not os.path.exists(copy)
    for name in mine + program:
        with open(os.path.join(built, name)) as f:
            assert f.read() == "mine", name

    a = t.start()
    t.settle(0.5)
    calls, gdi, user = [], ctypes.windll.gdi32, visual.u

    class Spy:
        def __init__(self, real, broken=""):
            self.real, self.broken = real, broken

        def __getattr__(self, name):
            def call(*args):
                calls.append(name)
                if name == self.broken:
                    raise OSError("no picture")
                return getattr(self.real, name)(*args)
            return call
    try:
        ctypes.windll.gdi32 = Spy(gdi)
        visual.grab(a, t.path("shot.png"))
        read = calls.index("GetDIBits")
        assert calls[:read].count("SelectObject") == 2, f"read while still selected: {calls}"
        calls.clear()
        visual.u = Spy(user, "PrintWindow")
        try:
            visual.grab(a, t.path("shot.png"))
        except OSError:
            pass
        assert {"DeleteObject", "DeleteDC", "ReleaseDC"} <= set(calls), f"not freed after a failure: {calls}"
    finally:
        ctypes.windll.gdi32, visual.u = gdi, user


@check
def quit_with_one_waiting(t):
    """Quit stops two downloads; that must not start the one that was waiting."""
    t.engine.JobProcess = Held
    t.start()
    for n in "abc":
        t.add(n)
    t.wait("two running", lambda: len(Held.runs) == 2)
    leave = os._exit

    def ending(code):
        time.sleep(0.5)
        leave(0 if len(Held.runs) == 2 else 3)
    os._exit = ending
    t.a._quit_now()  # ends this process


@check
def quit_as_it_finishes(t):
    """A part that is completed in the very moment of Quit is finished, not made again next time."""
    t.engine.JobProcess = Held
    t.start()
    pasted(t)
    t.a._set_part_mode(True)
    t.a.time_vars["in"].set("1:00")
    t.a._download()
    t.wait("the download", lambda: "downloading" in t.rows().values())
    Held.runs[0].finished = {"status": "done", "detail": "Done · 1080p", "filepath": t.path("d.mp4")}
    t.a._quit_now()  # ends this process


def finished_stays(t):
    saved = t.read("queue.json")["rows"][:1]
    assert [(r["status"], r["filepath"]) for r in saved] == [("done", t.path("d.mp4"))], saved


@check
def quit_after_it_finished(t):
    """Finished between the window's last look and Quit: an ordinary download being paused, and one already gone."""
    t.engine.JobProcess = Held
    t.start()
    t.add("a"), t.add("b")
    t.wait("both", lambda: list(t.rows().values()) == ["downloading"] * 2)
    real = t.a._poll_once

    def last_look():
        real()
        run("a").go.set()
        time.sleep(0.5)  # its thread is done and gone, the window doesn't know
        run("b").finished = {"status": "done", "detail": "Done"}
    t.a._poll_once = last_look
    t.a._quit_now()  # ends this process


def both_finished(t):
    saved = t.read("queue.json")["rows"]
    assert [r["status"] for r in saved] == ["done", "done"], saved


CHECKS["quit_after_it_finished"] = (quit_after_it_finished, both_finished)
CHECKS["quit_as_it_finishes"] = (quit_as_it_finishes, finished_stays)


@check
def part_pictures_late(t):
    """Pictures of one video that arrive after another was pasted are never shown for it."""
    import io
    a = t.start()
    go, asked = threading.Event(), []

    def fetch(url):
        asked.append(url)
        go.wait(10)
        b = io.BytesIO()
        t.app.Image.new("RGB", (480, 270), "red").save(b, "PNG")
        return b.getvalue()
    t.app.engine.fetch_thumbnail = fetch
    board = {"urls": ["https://i.example/1"], "w": 160, "h": 90, "cols": 3, "rows": 3, "fps": 0.015}
    pasted(t, storyboard={"strip": board, "large": board})
    a._set_part_mode(True)
    t.wait("the pictures to be asked for", lambda: asked)
    old = a.frames
    pasted(t, URL + "b")
    a._set_part_mode(True)
    a.time_vars["in"].set("1:00")
    a._time_typed("in")
    go.set()
    t.settle(0.8)
    assert a.frames is not old and a._frame_at is None
    assert a.timeline._base.getpixel((60, 20)) == (0x3A, 0x3D, 0x41), a.timeline._base.getpixel((60, 20))


@check
def preview_picture_late(t):
    """The title and versions show at once; the picture follows, also onto a row added meanwhile."""
    import io
    from PIL import Image
    t.engine.JobProcess = Held
    a = t.start()
    go = threading.Event()

    def fetch(_url):
        go.wait(20)
        b = io.BytesIO()
        Image.new("RGB", (64, 36), "red").save(b, "PNG")
        return b.getvalue()
    t.engine.fetch_thumbnail = fetch
    a._probe = lambda *_: {**info(1080), "duration": 600, "thumbnail": "https://i.example/a.jpg"}
    a._set_url_text(URL)
    t.wait("the details before the picture", lambda: a.info is not None, 5)
    assert a.versions and a._preview_img is None and "Loading" in a.thumb.cget("text"), a.thumb.cget("text")
    a._download()
    row = next(iter(a.rows.values()))
    assert row.thumb_img is None
    go.set()
    t.wait("the picture", lambda: a._preview_img is not None and row.thumb_img is not None)

    go.clear()
    a._set_url_text(URL + "b")
    t.wait("the next video", lambda: a.info_url == URL + "b", 5)
    a._download()
    other = next(r for r in a.rows.values() if r.job.url == URL + "b")
    a._probe = lambda *_: {**info(1080), "duration": 600}  # a third one, without a picture
    a._set_url_text(URL + "c")
    t.wait("the third video", lambda: a.info_url == URL + "c", 5)
    go.set()
    t.wait("its row's picture", lambda: other.thumb_img is not None)
    assert a._preview_img is None, "the picture of another video was shown"


@check
def part_quit(t):
    """A part that is running at Quit starts over next time, with nothing of it left on the disk."""
    t.engine.JobProcess = Held
    t.start()
    pasted(t)
    t.a._set_part_mode(True)
    t.a.time_vars["in"].set("1:00")
    t.a._download()
    t.wait("the download", lambda: "downloading" in t.rows().values())
    held, leave = Held.runs[0], os._exit
    os._exit = lambda code: leave(code if held.cleaned and not held.paused else 3)
    t.a._quit_now()  # ends this process


def part_quit_again(t):
    data = t.read("queue.json")
    saved = data["rows"]
    assert [r["status"] for r in saved] == ["queued"] and saved[0]["opts"]["parts"] == [[60, 600]], saved
    for parts, extra in (([["x", None]], {}), ([[10, 20], [30, 30.2]], {}), ([[10, 20]], {"playlist": True}), (None, {}), ({}, {})):
        bad = json.loads(json.dumps(data["rows"][0]))
        bad["opts"].update(parts=parts, **extra)
        data["rows"].append(bad)
    t.write("queue.json", data)
    t.engine.JobProcess = Held
    t.start()
    t.wait("it to start again", lambda: Held.runs)
    t.settle(0.4)
    assert [r.job.opts.parts for r in Held.runs] == [[[60, 600]]], "the unreadable one must not run whole"


CHECKS["part_quit"] = (part_quit, part_quit_again)


@check
def full_disk(t):
    """A download that can't even start says so on its row, and the ones after it still run."""
    real, fails = t.engine.tempfile.mkstemp, [2]

    def mkstemp(*a, **k):
        if k.get("prefix") == "ytdl_job_" and fails[0]:
            fails[0] -= 1
            raise OSError(28, "No space left on device")
        return real(*a, **k)
    t.engine.tempfile.mkstemp = mkstemp
    t.engine.child_cmd = lambda: [sys.executable, "-c", "print('{\"status\": \"done\", \"detail\": \"Done\"}')"]
    t.start()
    for n in "abcd":
        t.add(n)
    t.wait("every row to finish", lambda: all(s in ("done", "error") for s in t.rows().values()))
    assert sorted(t.rows().values()) == ["done", "done", "error", "error"], t.rows()
    failed = next(r for r in t.a.rows.values() if r.status == "error")
    assert "No space left" in failed.detail_text, failed.detail_text


@check
def two_at_once(t):
    t.engine.JobProcess = Held
    t.start()
    for n in "abcde":
        t.add(n)
    t.settle(0.6)
    assert sorted(t.rows().values()) == ["downloading"] * 2 + ["queued"] * 3, t.rows()
    for i in range(5):
        t.wait(f"download {i + 1} to start", lambda i=i: len(Held.runs) > i)
        Held.runs[i].go.set()
    t.wait("all five", lambda: set(t.rows().values()) == {"done"})
    assert Held.most == 2, f"{Held.most} downloads ran at once"
    order = [r.job.title for r in Held.runs]  # the first two start side by side, in either order
    assert sorted(order[:2]) == ["a", "b"] and order[2:] == ["c", "d", "e"], f"oldest first: {order}"


@check
def same_video_twice(t):
    """Two waiting, running or paused downloads must never write the same unfinished files."""
    t.engine.JobProcess = Held
    t.start()

    def add(title):
        t.a._set_url_text(URL)
        t.a._last_text = URL  # no lookup
        t.a._show_info(URL, info(1080), None)
        t.a.title_var.set(title)
        before = len(t.a.rows)
        t.a._download()
        t.settle(0.2)
        return len(t.a.rows) - before
    assert add("My name") == 1
    assert add("My name") == 0, "the same video with the same own title was added twice"
    assert add("MY NAME") == 0, "Windows treats these as one file name"
    assert "already in the list" in t.a.p_state.cget("text"), t.a.p_state.cget("text")
    assert add("Another name") == 1, "another name makes another file"
    run("My name").stop(pause=True)
    t.wait("the first to pause", lambda: t.rows()["My name"] == "paused")
    assert add("My name") == 0, "a paused one still owns its unfinished files"
    t.a.ab_var.set("128")
    assert add("My name") == 0, "the audio bitrate makes no difference to a video"
    # Try again on an older row, after the same download was added anew
    t.a._cancel_row(t.row("Another name"))
    run("Another name").stop()
    t.wait("the second to be over", lambda: t.rows()["Another name"] in ("cancelled", "done"))
    old = t.row("Another name")
    old.update_state(status="cancelled", detail="Cancelled")
    assert add("Another name") == 1
    before = len(t.a.rows)
    t.a._retry_row(old)
    assert len(t.a.rows) == before and old.winfo_exists() and old.status == "cancelled", t.rows()
    assert "already in the list" in t.a.p_state.cget("text")
    # Sound: every format is made from the same downloaded file
    t.a._set_mode("Audio")
    assert add("My song") == 1
    t.a.af_var.set("wav")
    assert add("My song") == 0 and "audio is already in the list" in t.a.p_state.cget("text")


@check
def resume_then_cancel(t):
    """Cancel removes a paused download's unfinished file, also while it waits to go on."""
    part = t.path("V - 1080p [x].f137.mp4")
    other = t.path("Someone else.mp4.part")
    for p in (part + ".part", other):
        open(p, "w").close()
    t.write("queue.json", {"version": 1, "rows": [{"key": "ab", "url": URL, "title": "V", "opts": {"out_dir": t.data},
                                                   "status": "paused", "progress": 0.4, "files": [part]}]})
    real = t.engine.JobProcess
    t.start()
    t.engine.JobProcess = Held
    t.add("a"), t.add("b")  # both places taken
    t.wait("two running", lambda: len(Held.runs) == 2)
    t.a._retry_row(t.row("V"), resume=True)
    assert t.rows()["V"] == "queued", t.rows()
    t.a._save_queue()
    saved = next(r for r in t.read("queue.json")["rows"] if r["title"] == "V")
    assert saved["files"] == [part], "a restart now would forget the unfinished file"
    t.engine.JobProcess = real
    t.a._cancel_row(t.row("V"))
    t.wait("the unfinished file to go", lambda: not os.path.exists(part + ".part"), 5)
    assert t.rows()["V"] == "cancelled" and os.path.exists(other), t.rows()


@check
def cancel_as_it_starts(t):
    """Cancel in the moment between a download starting and its row hearing of it."""
    import procs
    t.engine.child_cmd = lambda: [sys.executable, "-c", "import time; time.sleep(60)"]
    t.start()
    part = t.path("V [x].mp4")
    open(part + ".part", "w").close()
    row = t.add("V", files=[part])
    end = time.time() + 10
    while time.time() < end and not (t.a.active and next(iter(t.a.active.values())).proc):
        time.sleep(0.02)  # the window doesn't get to its events: the row still says "queued"
    helper = procs.tree(next(iter(t.a.active.values())).proc.pid)
    assert row.status == "queued" and helper, (row.status, helper)
    t.a._cancel_row(row)
    left = procs.still_running(helper)
    for pid in left:
        subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
    assert not left, f"the download went on after Cancel: {left}"
    t.wait("its place to be free", lambda: not t.a.active)
    t.settle()
    assert row.status == "cancelled" and not os.path.exists(part + ".part"), row.status


def damaged(broken):
    def step(t):
        t.write("queue.json", broken)
        t.start()
        t.settle(0.2)
        t.a._save_queue()
        assert os.path.exists(t.path("queue.json.bad")), "the damaged list was replaced with an empty one"
        with open(t.path("queue.json.bad"), encoding="utf-8") as f:
            assert f.read() == broken
        assert t.read("queue.json")["rows"] == []
    return step


# An unreadable queue.json is kept as queue.json.bad: cut off, not a list of downloads, not rows.
CHECKS["damaged_list"] = tuple(damaged(x) for x in ('{"version": 1, "rows": [{"url": "https://yo', "[1, 2]",
                                                    '{"rows": 5}', '{"rows": "broken"}'))


@check
def wrong_settings(t):
    """A value of the wrong type in settings.json falls back to that field's default; the app opens."""
    t.write("settings.json", {"version": 1, "tour_seen": True, "last_version_seen": "999.0.0", "out_dir": 5,
                              "mode": ["Audio"], "quality": [], "codec": {}, "audio_format": {},
                              "audio_bitrate": [1], "playlist": "yes", "subtitles": "yes",
                              "sub_langs": [["en"], {}, "fr"], "cookies": [], "date_in_name": "no"})
    a = t.start()
    t.settle(0.2)
    o = a._collect_options()
    got = (o.mode, o.quality, o.out_dir, o.cookies, o.subtitles, o.date_in_name)
    assert got == ("video", "1080p", t.app.default_download_dir(), "None", False, False), got
    assert a.sub_field.get() == "Off" and a.std_q == "1080p"


@check
def lookup_leaves_nothing(t):
    """A lookup that a newer link replaces, or that takes too long, ends with everything it started."""
    import procs
    code = ("import subprocess, sys, time; "
            "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], creationflags=0x08000000); "
            "time.sleep(60)")
    t.engine.child_cmd = lambda: [sys.executable, "-c", code]
    t.start()

    def lookup():
        """Start one; returns (its processes, what it ended with)."""
        t.a.fetch_token += 1
        token, ended = t.a.fetch_token, []

        def work():
            try:
                t.a._probe(token, URL, False, "None")
            except Exception as e:  # noqa: BLE001
                ended.append(type(e).__name__)
        threading.Thread(target=work, daemon=True).start()
        t.wait("the lookup's helper", lambda: token in t.a._probes)
        pid, full = t.a._probes[token].pid, {}
        want = 4 if sys.prefix != sys.base_prefix else 2  # a .venv's python.exe starts the real Python
        end = time.time() + 10
        while len(full) < want:
            assert time.time() < end, f"the lookup's own child never started: {full}"
            time.sleep(0.05)
            full = procs.tree(pid)
        return full, ended

    def gone(which, started, ended):
        left = procs.still_running(started)
        for pid in left:
            subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
        assert not left, f"{which}: still running: {left}"
        t.wait(f"{which} to end", lambda: ended, 5)

    started, ended = lookup()
    t.a.fetch_token += 1
    t0 = time.time()
    t.a._kill_probes()
    assert time.time() - t0 < 0.1, "stopping a lookup held up the window"
    gone("a replaced lookup", started, ended)
    t.app.LOOKUP_TIMEOUT = 3
    started, ended = lookup()
    gone("a lookup that took too long", started, ended)
    assert ended == ["_LookupFailed"], ended


@check
def one_lookup(t):
    """One lookup per link, and only the answer for the text in the box is shown."""
    a = t.start()
    seen, clip, go = [], [URL], threading.Event()

    def probe(token, url, *_):
        seen.append(url)
        if url.endswith("slow"):
            go.wait(20)
        return {**info(1080), "duration": 600}
    a._probe = probe
    a.clipboard_get = lambda: clip[0]

    class Focus:
        widget = a
    a._paste()
    t.settle(1.5)
    assert seen == [URL], f"a Paste looked it up {len(seen)} times"
    a.url_entry.insert("end", " ")  # typed around the same link
    t.settle(1.0)
    assert seen == [URL], seen
    a._set_url_text("not a link")
    t.settle(1.0)
    assert a.info is None and a.title_var.get() == "", "the old video stayed under text that isn't a link"
    a._set_url_text("")
    t.settle(0.8)
    clip[0] = URL + "c"
    a._on_focus(Focus)  # picked up from the clipboard
    t.settle(1.5)
    assert seen == [URL, URL + "c"], seen
    a._set_url_text(URL + "slow")
    t.wait("the slow lookup", lambda: URL + "slow" in seen)
    a._set_url_text(URL + "next")
    t.settle(0.2)  # seen, but not looked up yet
    go.set()
    t.settle(0.2)
    assert a.info_url != URL + "slow", "the answer for the earlier link was shown"
    t.wait("the newer link", lambda: a.info_url == URL + "next")


@check
def refused_links(t):
    """What the engine turns away before a lookup is turned away here (engine.link_problem, when it has one)."""
    a = t.start()
    t.engine.link_problem = lambda url: "Not a whole channel." if "/@" in url else None
    assert a._link_problem("https://www.youtube.com/@someone") == "Not a whole channel."
    assert a._link_problem("https://www.youtube.com/playlist?list=PLx") == t.app.NO_PLAYLISTS
    del t.engine.link_problem
    assert a._link_problem("https://www.tiktok.com/@someone") == t.engine.MANY_VIDEOS


@check
def quit_and_reopen(t):
    """Step 1: settings changed, five kinds of rows, Quit."""
    t.engine.JobProcess = Held
    a = t.start()
    a.best_var.set(True)
    a._best_changed()
    a.date_var.set(True)
    a.sub_var.set(True)
    for c, v in a.sub_lang_vars.items():
        v.set(c in ("fr", "ja"))
    a.ab_var.set("192")
    a.ck_var.set("firefox")
    a.dir_var.set(t.data)
    t.add("paused"), t.add("finishing")
    t.wait("two running", lambda: len(Held.runs) == 2)
    t.wait("their rows", lambda: t.rows()["finishing"] == "downloading")
    run("paused").files.append(t.path("p.mp4"))
    t.row("finishing").update_state(status="processing", detail="Merging")
    t.add("waiting")
    t.add("done"), t.add("failed")
    for title in ("done", "failed"):  # not taken by a worker: both are busy
        t.row(title).job.cancel.set()
    t.row("done").update_state(status="done", detail="Done · 1080p", filepath=t.path("d.mp4"), size="5 MB")
    t.row("failed").update_state(status="error", detail="Private video")
    t.add("just finished")
    t.settle(0.2)
    a.events.put(("job", t.row("just finished").job.id, {"status": "done", "detail": "Done"}))
    a._quit_now()  # before the window hears of it; ends this process


def reopened(t):
    """Step 2: everything is as it was; nothing that was running is lost."""
    t.engine.JobProcess = Held
    a = t.start()
    assert t.rows() == {"paused": "paused", "finishing": "queued", "waiting": "queued", "done": "done",
                        "failed": "error", "just finished": "done"}, t.rows()
    assert t.row("done").filepath == t.path("d.mp4") and t.row("failed").detail_text == "Private video"
    assert a.paused[t.row("paused").job.id].files == [t.path("p.mp4")], "Cancel could not clean up any more"
    t.wait("the waiting ones to start by themselves", lambda: len(Held.runs) == 2)
    assert {r.job.title for r in Held.runs} == {"finishing", "waiting"}, [r.job.title for r in Held.runs]
    o = a._collect_options()
    assert (o.quality, o.date_in_name, o.subtitles, o.sub_langs, o.audio_bitrate, o.cookies, o.out_dir) == \
        ("Best available", True, True, ["fr", "ja"], "192", "firefox", t.data), o
    assert a.best_var.get() is True, "the setting's tick"
    s = t.read("settings.json")
    assert s["tour_seen"] is True and s["last_version_seen"] == "999.0.0", s


CHECKS["quit_and_reopen"] += (reopened,)


@check
def subtitle_menu(t):
    """Off shows no language ticked and the first one clicked is switched on; older settings mean the same."""
    a = t.start()

    def click(name):
        a._sub_menu()
        t.settle(0.3)
        m = t.app.PopupMenu.current
        row, action = next((r, x) for r, x in m.rows if r.text == name)
        m._choose(row, action)
        t.settle(0.1)
        t.app.close_popup()

    def state():
        ticked = [c for c, v in a.sub_lang_vars.items() if v.get()]
        o = a._collect_options()
        return o.subtitles, ticked
    click("English")
    assert state() == (True, ["en"]), state()
    click("No subtitles")
    assert state() == (False, []), state()
    click("Arabic")
    assert state() == (True, ["ar"]), state()
    click("Arabic")
    assert state() == (False, []), state()
    for saved, want in (({"subtitles": True, "sub_langs": ["fr", "ja"]}, (True, ["fr", "ja"])),
                        ({"subtitles": True}, (True, ["en", "ar"])),
                        ({"subtitles": False, "sub_langs": ["en", "ar"]}, (False, []))):
        a.settings = saved
        a._load_settings_into_ui()
        assert state() == want, (saved, state())


@check
def quit_right_after_cancel(t):
    """Step 1: Cancel, then Quit before the download has really stopped."""
    import procs
    part = t.path("V [x].mp4")
    code = ("import json, time; "
            f"print(json.dumps(dict(status='downloading', progress=0.3, detail='x', file={part!r})), flush=True); "
            "time.sleep(60)")
    t.engine.child_cmd = lambda: [sys.executable, "-c", code]
    t.start()
    open(part + ".part", "w").close()
    row = t.add("V")
    t.wait("the download", lambda: row.status == "downloading")
    t.write("helper.json", procs.tree(next(iter(t.a.active.values())).proc.pid))
    t.a._cancel_row(row)
    t.a._quit_now()  # ends this process


def stayed_cancelled(t):
    import procs
    left = procs.still_running({int(p): exe for p, exe in t.read("helper.json").items()}, 0)
    t.engine.JobProcess = Held
    t.start()
    assert t.rows() == {"V": "cancelled"}, f"a cancelled download came back: {t.rows()}"
    assert not left and not os.path.exists(t.path("V [x].mp4.part")), left


CHECKS["quit_right_after_cancel"] += (stayed_cancelled,)


# --------------------------------------------------------------------------- #
# Outside: one process per step
# --------------------------------------------------------------------------- #
def inside(name, step, root) -> None:
    sys.path[:0] = [root, HERE]
    data = os.environ["YTDL_TEST_DATA_DIR"]
    try:
        CHECKS[name][step](T(data))
        code = 0
    except Exception:  # noqa: BLE001
        traceback.print_exc()
        code = 1
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)


def main(argv) -> int:
    root = os.path.abspath(argv[argv.index("--app") + 1]) if "--app" in argv else ROOT
    names = [argv[argv.index("--only") + 1]] if "--only" in argv else list(CHECKS)
    failed = 0
    for name in names:
        data = tempfile.mkdtemp(prefix="ytdl_app_")
        why = ""
        for step in range(len(CHECKS[name])):
            proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--inside", name, str(step), root],
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                    errors="replace", creationflags=0x08000000,
                                    env=dict(os.environ, YTDL_TEST_DATA_DIR=data, YTDL_TEST_BEHIND="1",
                                             PYTHONIOENCODING="utf-8"))
            try:
                out = proc.communicate(timeout=90)[0]
            except subprocess.TimeoutExpired:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
                out = proc.communicate()[0] + "\nstill running after 90 s"
            if proc.returncode:
                why = out.strip() or f"ended with code {proc.returncode}"
                break
        shutil.rmtree(data, ignore_errors=True)
        failed += bool(why)
        print(f"FAIL  {name}: {why.splitlines()[-1]}\n{why}" if why else f"PASS  {name}", flush=True)
    print(f"\n{len(names) - failed} passed, {failed} failed")
    return 1 if failed else 0


if __name__ == "__main__":
    if "--inside" in sys.argv:
        i = sys.argv.index("--inside")
        inside(sys.argv[i + 1], int(sys.argv[i + 2]), sys.argv[i + 3])
    sys.exit(main(sys.argv[1:]))
