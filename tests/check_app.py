"""Checks of the window's own logic (app.py): the queue, the remembered list, settings, lookups.

    .venv\\Scripts\\python.exe tests\\check_app.py                        all checks (no internet)
    .venv\\Scripts\\python.exe tests\\check_app.py --only quit_and_reopen  one check (or a,b,c)
    --app <folder>                                                     another copy of the app (e.g. an older one)
    --limit <seconds>                                                  how long one step may take (usually 90)

Each check runs the real App in a process of its own, with its own settings folder. All of it happens on a Windows
desktop of its own that nobody sees, so no window can come to the front or take the keyboard (runner.on_hidden_desktop). Downloads and lookups are stand-ins: nothing goes online.
A check with several steps starts the app once per step, on the same folder, like closing and reopening it.

A step only passes when it says that it reached its end. One in which the app ends this process says so: t.quit().
An error the app only writes into its log (behind a button, in a timer, in a thread) fails the step, unless the step
makes it happen on purpose: t.expect("words of that error", how often).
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
import tkinter
import traceback

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
import runner  # noqa: E402

LIMIT = 90  # seconds for one step; a step with more to do has a `limit` of its own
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
        self.cleaned = how == "cancelled"
        emit(**{"status": how, "detail": how.title(), **(self.finished or {})})

    def stop(self, pause=False):
        self.paused, self.stopped = pause, True
        self.go.set()

    def cleanup(self):
        self.cleaned = True
        return []


def no_clipboard(app):
    """The real clipboard is neither read (it may hold a link, which would be looked up) nor changed."""
    def empty(self, **k):
        raise tkinter.TclError("the tests have no clipboard")
    app.App.clipboard_get = empty
    app.App.clipboard_clear = app.App.clipboard_append = lambda self, *a, **k: None
    app.Row.clipboard_clear = app.Row.clipboard_append = lambda self, *a, **k: None


def run(title):
    """The latest stand-in download with this title."""
    return next(r for r in reversed(Held.runs) if r.job.title == title)


class T:
    """What a step works with: the app, its data folder and a few shortcuts."""

    def __init__(self, data):
        import engine
        self.data, self.engine, self.a = data, engine, None

    def tell(self, *what):
        """For the process outside, which decides whether the step passed."""
        with open(os.environ["YTDL_TEST_REPORT"], "a", encoding="utf-8") as f:
            f.write(json.dumps(what) + "\n")

    def doing(self, what):
        """Named when the step breaks off here."""
        self.tell("doing", what)

    def expect(self, words, times=1):
        """This step makes an error happen that the app writes into its log, this many times. Without it the step
        fails, too. `words`: from the first or last line of that error."""
        self.tell("expect", words, times)

    def quit(self, right=lambda: True, how=None):
        """The end of a step in which the app has to end itself, and with it this process. right(): whether all is as
        it should be by then. Only the app's own last step counts, not whatever else ends the process."""
        leave = os._exit
        last_step = "_end" if hasattr(self.app.App, "_end") else "_quit_now"  # the second: before 1.9.1

        def ending(code):
            by = traceback.extract_stack()[-2]  # who called os._exit
            good = code == 0 and (by.name, os.path.basename(by.filename)) == (last_step, "app.py") and right()
            self.tell(*(["over"] if good else ["wrong", "the app ended itself, but not as it should have been"]))
            leave(0 if good else 3)
        os._exit = ending
        (how or self.a._quit_now)()
        raise AssertionError("the app is still open after Quit")

    def click(self, w, x, y, events):
        """These mouse events at this place of a widget, sent to what a mouse would really hit there."""
        across, down = w.winfo_rootx() + x, w.winfo_rooty() + y

        def reached():  # not yet while a window or list is only just appearing
            hit = self.a.winfo_containing(across, down)
            return hit if (str(hit) + ".").startswith(str(w) + ".") else None
        end = time.monotonic() + 5
        while not (hit := reached()):
            assert time.monotonic() < end, f"a click on {w} hits {self.a.winfo_containing(across, down)}"
            self.settle(0.05)
        for event in events:
            hit.event_generate(event, x=across - hit.winfo_rootx(), y=down - hit.winfo_rooty())

    def press(self, w):
        """A click in the middle of a button or box, which a person has to be able to see and reach."""
        self.a.update()
        assert w.winfo_viewable(), f"it can't be seen: {w}"
        self.click(w, w.winfo_width() // 2, w.winfo_height() // 2, ("<Enter>", "<Button-1>", "<ButtonRelease-1>"))
        self.settle(0.1)

    def choose(self, field, text):
        """Open the list of this box and click the line with this text."""
        self.press(field)
        self.wait("the list", lambda: self.app.PopupMenu.current is not None)
        menu = self.app.PopupMenu.current
        line = next((r for r, _ in menu.rows if r.text == text), None)
        assert line, f"{text!r} isn't in the list: {[r.text for r, _ in menu.rows]}"
        self.settle(0.1)
        self.click(menu.canvas, 30, (line.top + line.bottom) // 2, ("<Motion>", "<ButtonRelease-1>"))
        self.settle(0.2)

    def over(self, before):
        """The step is done: what it started in the background has an end too, and what is due now still happens."""
        for _ in range(2):  # what closes or reports can start something once more
            runner.threads_done(before)
            try:
                self.a.update()
            except (AttributeError, tkinter.TclError):  # no window, or the step closed it
                pass
        runner.threads_done(before)
        self.tell("over")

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
        no_clipboard(app)
        app.default_download_dir = lambda: self.path("Downloads")  # never the real one, whatever goes wrong
        self.tell("started")
        self.app, self.a = app, app.App()
        self.a.unbind("<FocusIn>")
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
def another_codec_is_another(t):
    """"1080p, H.264" added before the lookup, then the 1080p VP9 version picked by hand: two different files."""
    t.engine.JobProcess = Held
    a = t.start()
    job = t.engine.Job(a.next_id, URL, t.engine.Options(out_dir=a._collect_options().out_dir, quality="1080p"), title="",
                       cancel=threading.Event())
    a._enqueue(job)
    both = info(1080)
    vp9 = {**both["analysis"]["versions"][0], "vid": "248", "aid": "251", "family": "VP9", "merge": None}
    both["analysis"]["versions"].append(vp9)
    a._set_url_text(URL)
    a._last_text = URL  # no lookup
    a._show_info(URL, both, None)
    a._pick_version(a.versions["1080p"][0])
    a._download()
    assert len(a.rows) == 1, "its H.264 version is what the first one makes"
    a._pick_version(a.versions["1080p"][1])
    a._download()
    assert len(a.rows) == 2, a.p_state.cget("text")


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
    t.expect("made to fail")  # the lookup below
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
        raise t.app._LookupFailed("made to fail")
    a._probe = broken
    a._set_url_text(URL + "c")
    a._download()
    t.wait("the failed lookup", lambda: a.p_state.cget("text") == "made to fail")
    a._download()  # as before: a link that can't be read may still be tried whole
    t.wait("it to be added", lambda: a.rows)


@check
def read_again_keeps_choices(t):
    """Another browser sign-in reads the same video again: the parts, the title and the version stay, and Add to
    queue waits instead of taking the whole video."""
    t.engine.JobProcess = Held
    a = t.start()
    t.expect("made to fail")  # the lookup below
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
        raise t.app._LookupFailed("made to fail")
    a._probe = broken
    a._signin_changed()
    t.wait("the failed lookup", lambda: a.p_state.cget("text") == "made to fail")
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
def read_again_loses_the_parts(t):
    """A video read again that no longer has any of the chosen parts, or can't be cut at all: Part of it stays
    on and Add to queue waits for new parts or a click on Whole video. It never takes the whole video by itself."""
    t.engine.JobProcess = Held
    a = t.start()
    answer = {**info(1080), "duration": 600}
    a._probe = lambda *_: dict(answer)

    def read_again(**k):
        old = a.info
        answer.update(k)
        a._signin_changed()
        t.wait("the video read again", lambda: a.info is not old)
        t.settle(0.3)

    def held(why):
        a._download()
        t.settle(0.2)
        assert not a.rows, f"{why}: queued {[r.job.opts.parts for r in a.rows.values()]}"
        said = a.p_state.cget("text")
        assert "Whole video" in said, (why, said)

    pasted(t, **answer)
    a._set_part_mode(True)
    a.time_vars["in"].set("1:00"), a.time_vars["out"].set("2:00")
    a._take_times()
    read_again(duration=30)  # both ends are past it now
    assert a.part_on, "Part of it was switched off"
    held("no part left")
    read_again()  # read once more: the range shown now is not one the user chose
    held("read a second time")
    a.time_vars["in"].set("0:05"), a.time_vars["out"].set("0:20")
    a._download()
    assert [r.job.opts.parts for r in a.rows.values()] == [[[5, 20]]], a.p_state.cget("text")

    a.rows.clear()
    read_again(duration=600, live=True)  # can't be cut at all
    assert str(a.part_btns[True].cget("fg_color")) != "transparent", "Part of it no longer shows as chosen"
    assert a.part_btns[False].cget("state") == "normal", "Whole video can't be clicked"
    held("can't be cut")
    a.part_btns[False].invoke()
    assert str(a.part_btns[True].cget("fg_color")) == "transparent" and "Ready" in a.p_state.cget("text")
    a._download()
    assert [r.job.opts.parts for r in a.rows.values()] == [[]], a.p_state.cget("text")


@check
def read_again_of_a_shorter_video(t):
    """A shorter video this time: a part that would now be all of it waits for the user, and a time typed into a
    part that fell away doesn't move into another one."""
    t.engine.JobProcess = Held
    a = t.start()
    answer = {**info(1080), "duration": 600}
    a._probe = lambda *_: dict(answer)

    def read_again(duration):
        old = a.info
        answer["duration"] = duration
        a._signin_changed()
        t.wait("the video read again", lambda: a.info is not old)
        t.settle(0.3)

    pasted(t, **answer)
    a._set_part_mode(True)
    a.time_vars["out"].set("1:00")  # the first minute
    a._take_times()
    read_again(45)
    a._download()
    t.settle(0.2)
    assert not a.rows, f"the whole video was queued for a part: {[r.job.opts.parts for r in a.rows.values()]}"
    assert a.part_on and "Whole video" in a.p_state.cget("text"), a.p_state.cget("text")
    a._switch_part(False)

    pasted(t, url=URL + "two", duration=600)
    a._set_url_text(URL + "two")
    answer["duration"] = 600
    a._set_part_mode(True)
    a.parts[:] = [[10.0, 60.0], [100.0, 200.0]]
    a.timeline.active = 1
    a._paint_parts()
    a.time_vars["in"].set("0:30")  # typed into the second part, not used yet
    read_again(90)  # the second part is past the end now
    a._download()
    got = [r.job.opts.parts for r in a.rows.values()]
    assert got == [[[10, 60]]], f"the typed time moved into another part: {got}"


@check
def typed_time_survives_a_new_read(t):
    """A time typed but not used yet is still there when the video has been read again."""
    t.engine.JobProcess = Held
    a = t.start()
    go = threading.Event()

    def probe(*_):
        go.wait(20)
        return {**info(1080), "duration": 600}
    a._probe = probe
    pasted(t, duration=600)
    a._set_part_mode(True)
    old = a.info
    a._signin_changed()
    t.settle(0.2)
    a.time_vars["in"].set("1:00")  # still in its box when the answer comes
    go.set()
    t.wait("the video read again", lambda: a.info is not old)
    t.settle(0.2)
    assert a.time_vars["in"].get() == "1:00", a.time_vars["in"].get()
    a._download()
    assert [r.job.opts.parts for r in a.rows.values()] == [[[60, 600]]], a.p_state.cget("text")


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

    def nothing_new():
        time.sleep(0.5)
        return len(Held.runs) == 2 and Held.now == 0
    t.quit(nothing_new)


@check
def question_before_update(t):
    """Restart to update says what really happens to what is running: only ordinary downloads can be resumed."""
    t.engine.JobProcess = Held
    a = t.start()
    t.add("plain")
    job = t.engine.Job(a.next_id, URL + "cut", t.engine.Options(out_dir=t.data, parts=[[1, 5]]), title="cut",
                       cancel=threading.Event())
    a._enqueue(job)
    t.add("finishing")
    t.wait("two to run", lambda: list(t.rows().values()).count("downloading") == 2)
    t.row("finishing").update_state(status="processing")
    a.app_dl = ("ready", "9.9.0", t.path("setup.exe"))

    def asked():
        a.restart_to_update()
        t.settle(0.3)
        dlg = [w for w in a.winfo_children() if isinstance(w, t.app.ConfirmDialog)][-1]
        said = dlg.body.cget("text")
        dlg.destroy()
        return said
    said = asked()
    assert "resume" in said and "parts of a video" in said and "being finished" in said, said
    t.row("plain").update_state(status="queued")
    t.row("finishing").update_state(status="queued")
    said = asked()
    assert "parts of a video" in said and "resume" not in said and "finished" not in said, said
    t.row("cut").update_state(status="queued")
    said = asked()
    assert "resume" not in said and "parts" not in said and "are kept" in said, said


def update_ready(t):
    """The app with a download going on and an update that is ready; what it does is written to `did`."""
    t.engine.JobProcess = Held
    a = t.start()
    row, did = t.add("V", files=[t.path("V.part")]), []
    t.wait("it", lambda: row.status == "downloading")
    t.write("setup.exe", "x")
    a.app_dl = ("ready", "9.9.0", t.path("setup.exe"))
    a._update_info = lambda: {}
    t.app.appinfo.verify_installer = lambda *_: True

    def popen(cmd, **k):
        did.append(("/UPDATE" in cmd, Held.now, [r["status"] for r in t.read("queue.json")["rows"]]))
    t.app.subprocess.Popen = popen
    t.app.os._exit = lambda code: did.append("left")
    a.destroy = lambda: None
    a.restart_to_update()
    a._confirm_update = next(w for w in a.winfo_children() if isinstance(w, t.app.ConfirmDialog))
    return a, row, did


@check
def update_stops_first(t):
    """Restart to update: the downloads stop, the list is saved as it is then, and only then the installer starts."""
    a, row, did = update_ready(t)
    a._confirm_update.confirm_btn.invoke()
    assert did == [(True, 0, ["paused"]), "left"], did


@check
def update_not_saved(t):
    """The list can't be saved at the end: no installer without "Update anyway", and otherwise all goes on."""
    a, row, did = update_ready(t)
    t.add("W"), t.add("X")
    t.wait("the second", lambda: t.rows()["W"] == "downloading")
    a._save_queue()
    os.mkdir(t.path("queue.json.tmp"))
    a._confirm_update.confirm_btn.invoke()
    ask = a._quit_dialog
    said = ask.body.cget("text")
    assert did == [] and Held.now == 0 and "can't be saved" in said and "go on" in said, (did, Held.now, said)
    assert ask.confirm_btn.cget("text") == "Update anyway"
    a._on_close()
    assert a._quit_dialog is ask, "asked twice"
    ask.keep_btn.invoke()
    t.wait("both to go on", lambda: list(t.rows().values()) == ["downloading", "downloading", "queued"])
    assert run("V").job.files == [t.path("V.part")] and run("V").job.opts.resumed, "it started from zero"
    run("W").go.set()
    t.wait("the third", lambda: t.rows()["X"] == "downloading")
    assert did == []
    a.restart_to_update()
    next(w for w in a.winfo_children() if isinstance(w, t.app.ConfirmDialog)).confirm_btn.invoke()
    a._quit_dialog.confirm_btn.invoke()
    assert len(did) == 2 and did[0][:2] == (True, 0) and did[1] == "left", did


@check
def update_does_not_start(t):
    """The installer can't be started: the app is still there and says so, and its downloads go on."""
    t.engine.JobProcess = Held
    a, answer, fetched = installed_copy(t)
    answer[0] = release(t, "9.0.0")
    check_for_update(t)
    a.about.destroy()
    row, left = t.add("V"), []
    t.wait("it", lambda: row.status == "downloading")
    t.app.os._exit = lambda code: left.append(1)
    a.destroy = lambda: None

    def popen(cmd, **k):
        raise OSError("made to fail")
    real_popen, t.app.subprocess.Popen = t.app.subprocess.Popen, popen
    a._run_update()
    t.app.subprocess.Popen = real_popen
    assert Held.runs[0].paused, "nothing was stopped"
    t.wait("it to go on", lambda: row.status == "downloading" and len(Held.runs) == 2)
    said = a.about.app_upd_lbl.cget("text")
    assert not left and a.app_dl[0] == "failed" and "couldn't start" in said, (left, a.app_dl, said)
    assert a.about.app_upd_btn.winfo_manager() and a.about.app_upd_btn.cget("text") == "Try again"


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
    t.quit()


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
    t.quit()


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


def installed_copy(t):
    """An installed copy of the app with stand-ins for GitHub; installers are "downloaded" from local files into
    the data folder, which stands in for the temp folder. answer[0]: what GitHub says the newest release is."""
    import appinfo

    a = t.start()
    tempfile.tempdir = t.data
    t.app.INSTALLED = True
    answer, fetched = [None], []

    def newest(repo, timeout=10):
        if isinstance(answer[0], BaseException):
            raise answer[0]
        return dict(answer[0])
    real = appinfo.download_file

    def download(url, dest, progress=None, **k):
        fetched.append(os.path.basename(dest))
        return real(url, dest, progress, **k)

    def no_changelog(repo, tag, timeout=10):
        raise OSError("offline")
    appinfo.latest_app_release_info, appinfo.download_file, appinfo.fetch_changelog = newest, download, no_changelog
    a.open_about()
    return a, answer, fetched


def release(t, version, digest=None):
    """A release as appinfo.parse_release gives it, with a made-up installer behind it."""
    import hashlib
    import pathlib

    body = b"MZ" + version.encode() + b"\0" * 1_100_000
    asset = t.path(f"asset-{version}.bin")
    with open(asset, "wb") as f:
        f.write(body)
    return {"version": version, "tag": "v" + version, "setup_url": pathlib.Path(asset).as_uri(),
            "page": "https://github.com/alistotleLB/YT-Downloader/releases/tag/v" + version,
            "digest": digest or "sha256:" + hashlib.sha256(body).hexdigest(), "size": len(body),
            "notes": [("Thing of " + version, "does it.")]}


def check_for_update(t):
    t.a.check_app()
    t.wait("the answer", lambda: t.a.app_update[0] != "checking")
    t.wait("the download", lambda: t.a.app_dl[0] != "downloading")
    t.settle(0.2)


def installers(t):
    return sorted(n for n in os.listdir(t.data) if n.startswith("YT-Downloader-Setup-"))


def update_fetched(t):
    a, answer, fetched = installed_copy(t)
    t.write("YT-Downloader-Setup-1.0.0.exe", "an old one")
    t.write("YT-Downloader-Setup-1.2.0.exe.part", "half of one")
    answer[0] = release(t, "9.0.0")
    check_for_update(t)
    assert a.app_dl[0] == "ready" and fetched == ["YT-Downloader-Setup-9.0.0.exe"], (a.app_dl, fetched)
    assert installers(t) == ["YT-Downloader-Setup-9.0.0.exe"], installers(t)


def update_reused(t):
    a, answer, fetched = installed_copy(t)
    answer[0] = release(t, "9.0.0")
    check_for_update(t)
    assert a.app_dl[0] == "ready" and fetched == [], ("downloaded again", a.app_dl, fetched)
    assert "ready to install" in a.about.app_upd_lbl.cget("text")


CHECKS["update_downloaded_once"] = (update_fetched, update_reused)


@check
def update_damaged(t):
    """A download that isn't the file GitHub describes is deleted, said so, and only fetched again on request;
    the file is checked once more before it is started."""
    a, answer, fetched = installed_copy(t)
    started = []
    a._quit_now = lambda then=None: then()  # what the real one does, without ending the test

    def popen(cmd, **k):
        started.append(cmd)
        raise OSError("a test starts nothing")
    real_popen, t.app.subprocess.Popen = t.app.subprocess.Popen, popen
    good = release(t, "9.0.0")
    answer[0] = dict(good, digest="sha256:" + "0" * 64)
    check_for_update(t)
    said = a.about.app_upd_lbl.cget("text")
    assert a.app_dl[0] == "failed" and "damaged" in said and installers(t) == [], (a.app_dl, said, installers(t))
    assert a.about.app_upd_btn.winfo_manager() and a.about.app_upd_btn.cget("text") == "Try again"
    check_for_update(t)
    t.settle(0.5)
    assert len(fetched) == 1, ("it kept downloading", fetched)
    answer[0] = good
    check_for_update(t)  # GitHub describes the file differently now: worth a new try
    assert a.app_dl[0] == "ready" and len(fetched) == 2, (a.app_dl, fetched)

    with open(a.app_dl[2], "r+b") as f:  # changed while it waited, same size
        f.seek(5000)
        f.write(b"x")
    a._run_update()
    t.settle(0.2)
    assert started == [] and a.app_dl[0] == "failed" and installers(t) == [], (started, a.app_dl, installers(t))
    assert "damaged" in a.about.app_upd_lbl.cget("text")
    a.about.app_upd_btn.invoke()  # Try again
    t.wait("the new download", lambda: a.app_dl[0] == "ready")
    a._run_update()
    assert len(started) == 1 and "/UPDATE" in started[0], started
    t.app.subprocess.Popen = real_popen


@check
def restart_starts_installer_last(t):
    """Restart to update: downloads are stopped and the list saved (_quit_now) before the installer starts, and
    it is told this copy's folder as its last, unquoted argument, as NSIS wants."""
    a, answer, fetched = installed_copy(t)
    answer[0] = release(t, "9.0.0")
    check_for_update(t)
    started, later = [], []
    real_popen, t.app.subprocess.Popen = t.app.subprocess.Popen, lambda cmd, **k: started.append(cmd)
    a._quit_now = lambda then=None: later.append(then)
    t.app.APP_DIR = t.path("Some folder (x86)")
    a.restart_to_update()
    t.settle(0.3)
    t.app.subprocess.Popen = real_popen
    assert len(later) == 1 and later[0] and not started, ("started before the app was closed", started, later)
    t.app.subprocess.Popen = lambda cmd, **k: started.append(cmd)
    later[0]()
    t.app.subprocess.Popen = real_popen
    assert started == [f'"{a.app_dl[2]}" /UPDATE /D={t.app.APP_DIR}'], started


@check
def restart_looks_again(t):
    """Between "Restart to update" and the installer's start, downloads are stopped and a question can wait for any
    time: a release withdrawn or a file changed meanwhile is not started, and the app says so."""
    import appinfo

    a, answer, fetched = installed_copy(t)
    started, later = [], []
    a._quit_now = lambda then=None: later.append(then)

    def press():
        answer[0] = release(t, "9.0.0")
        check_for_update(t)
        a.restart_to_update()
        t.settle(0.3)

    def then() -> bool:
        real, t.app.subprocess.Popen = t.app.subprocess.Popen, lambda cmd, **k: started.append(cmd)
        try:
            return later[-1]()
        finally:
            t.app.subprocess.Popen = real

    press()
    answer[0] = appinfo.NoRelease()  # withdrawn while the question was open
    check_for_update(t)
    assert then() is False and not started, ("a withdrawn release was started", started)
    assert "wasn't installed" in a.p_state.cget("text"), a.p_state.cget("text")

    press()
    with open(a.app_dl[2], "r+b") as f:  # changed meanwhile, same size
        f.seek(5000)
        f.write(b"x")
    assert then() is False and not started and a.app_dl[0] == "failed", (started, a.app_dl)

    press()  # the answer that it is withdrawn is still waiting to be read
    a.events.put(("app_latest", a._app_seq, None, None, None, None, [], None))
    a._app_checked, real = (lambda *x: setattr(a, "app_dl", ("idle",))), a._app_checked
    assert then() is False and not started, ("started before the last answer was read", started)
    a._app_checked = real

    press()
    n, offer = len(later), a._offer()
    answer[0] = release(t, "9.1.0")  # a newer one became ready while the question was open
    check_for_update(t)
    a._run_update(offer)
    assert len(later) == n and a.app_dl[:2] == ("ready", "9.1.0"), "another version than the accepted one"


@check
def update_needs_checksum(t):
    """A release GitHub gives no checksum for, or whose installer is taken down, is never fetched, reused or
    started: About offers the release page instead."""
    a, answer, fetched = installed_copy(t)

    def offered(release_):
        answer[0] = release_
        check_for_update(t)
        btn = a.about.app_upd_btn
        assert a.app_dl == ("idle",) and btn.winfo_manager() and btn.cget("text") == "Get 9.0.0", (
            a.app_dl, a.about.app_upd_lbl.cget("text"), btn.winfo_manager() and btn.cget("text"))

    good = release(t, "9.0.0")
    shutil.copy(t.path("asset-9.0.0.bin"), t.path("YT-Downloader-Setup-9.0.0.exe"))  # as if fetched earlier
    offered(dict(good, digest=None))
    assert fetched == [], fetched
    answer[0] = good
    check_for_update(t)
    assert a.app_dl[:2] == ("ready", "9.0.0"), a.app_dl
    offered(dict(good, setup_url=None, digest=None, size=None))  # the installer is taken off the release
    answer[0] = good
    check_for_update(t)
    assert a.app_dl[:2] == ("ready", "9.0.0"), a.app_dl
    offered(dict(good, digest=None))  # now without a checksum


@check
def update_follows_releases(t):
    """"Ready to install" always belongs to the newest release: replaced by a newer one, gone when it is
    withdrawn, kept when the check fails; a replaced download says nothing any more."""
    import appinfo

    a, answer, fetched = installed_copy(t)
    answer[0] = release(t, "9.0.0")
    check_for_update(t)
    assert a.app_dl[:2] == ("ready", "9.0.0")
    answer[0] = OSError("offline")
    check_for_update(t)
    assert a.app_dl[:2] == ("ready", "9.0.0") and "ready to install" in a.about.app_upd_lbl.cget("text")

    answer[0] = release(t, "9.1.0")
    check_for_update(t)
    assert a.app_dl[:2] == ("ready", "9.1.0") and installers(t) == ["YT-Downloader-Setup-9.1.0.exe"], (
        a.app_dl, installers(t))
    a.show_update_notes()
    t.settle(0.3)
    dlg = [w for w in a.about.winfo_children() if isinstance(w, t.app.ConfirmDialog)][-1]
    assert "Thing of 9.1.0" in dlg.body.cget("text") and "9.0.0" not in dlg.body.cget("text")
    dlg.destroy()

    for gone in (getattr(appinfo, "NoRelease", RuntimeError)(), release(t, t.app.APP_VERSION)):
        answer[0] = release(t, "9.1.0")
        check_for_update(t)
        assert a.app_dl[:2] == ("ready", "9.1.0"), a.app_dl
        answer[0] = gone  # the release was withdrawn, or the newest is the one installed
        check_for_update(t)
        said = a.about.app_upd_lbl.cget("text")
        assert a.app_dl == ("idle",) and "ready" not in said and not a.app_upd_foot.winfo_manager(), (a.app_dl, said)
    assert installers(t) == [], installers(t)

    # A download still running when a newer release appears: it stops, and nothing late from it counts.
    hold, late = threading.Event(), []
    wrapped = appinfo.download_file

    def slow(url, dest, progress=None, **k):
        if "9.2.0" in dest:
            hold.wait(30)
            try:
                if progress:
                    progress(0.5)
                late.append("went on")
            except Exception:
                late.append("stopped")
                raise
        return wrapped(url, dest, progress, **k)
    appinfo.download_file = slow
    answer[0] = release(t, "9.2.0")
    a.check_app()
    t.wait("the slow download", lambda: a.app_dl[:2] == ("downloading", "9.2.0"))
    answer[0] = release(t, "9.3.0")
    a.check_app()
    t.wait("the newer one", lambda: a.app_dl[:2] == ("ready", "9.3.0"))
    hold.set()
    t.wait("the old one to end", lambda: late)
    t.settle(0.5)
    assert late == ["stopped"] and a.app_dl[:2] == ("ready", "9.3.0"), (late, a.app_dl)


@check
def update_late_answers(t):
    """What was overtaken changes nothing on disk: an older check that ends late removes no installer, and an
    older download that is past its last progress report does not replace the newer file."""
    import hashlib

    import appinfo

    a, answer, fetched = installed_copy(t)
    newest = appinfo.latest_app_release_info
    hold, asked = threading.Event(), []

    def first_is_slow(repo, timeout=10):
        r = newest(repo)
        asked.append(r["version"])
        if len(asked) == 1:
            hold.wait(30)
        return r
    appinfo.latest_app_release_info = first_is_slow
    answer[0] = release(t, "9.2.0")
    a.check_app()
    t.wait("the first check", lambda: asked)
    answer[0] = release(t, "9.3.0")
    check_for_update(t)
    assert a.app_dl[:2] == ("ready", "9.3.0"), a.app_dl
    hold.set()
    t.settle(1.0)
    assert installers(t) == ["YT-Downloader-Setup-9.3.0.exe"], installers(t)

    # The same version published twice: the first file is still being checked when the second one is in place.
    appinfo.latest_app_release_info = newest
    first = release(t, "9.4.0")
    body = b"MZ" + b"second" + bytes(1_100_000)
    with open(t.path("second.bin"), "wb") as f:
        f.write(body)
    second = dict(first, setup_url=first["setup_url"].replace("asset-9.4.0.bin", "second.bin"), size=len(body),
                  digest="sha256:" + hashlib.sha256(body).hexdigest())
    check, hold, checking, over = appinfo._check_installer, threading.Event(), [], []

    def slow_check(path, digest, size):
        check(path, digest, size)
        if path.endswith(".part") and digest == first["digest"]:
            checking.append(path)
            hold.wait(30)
            over.append(path)
    appinfo._check_installer = slow_check
    answer[0] = first
    a.check_app()
    t.wait("the first file", lambda: checking)
    answer[0] = second
    a.check_app()
    t.wait("the second", lambda: a.app_dl[:2] == ("ready", "9.4.0"))
    hold.set()
    t.wait("the first to end", lambda: over)
    t.settle(0.5)
    appinfo._check_installer = check
    with open(a.app_dl[2], "rb") as f:
        assert f.read() == body, "the older download replaced the newer file"
    assert installers(t) == ["YT-Downloader-Setup-9.4.0.exe"], installers(t)


@check
def whats_new_before_update(t):
    """"See what's new" lists every version after this one, from the new version's own changelog, and scrolls."""
    import appinfo

    a, answer, fetched = installed_copy(t)
    general = "- General performance and stability improvements.\n"
    log = ("## 9.1.0\n- **Nine one:** a.\n" + general + "## 9.0.0\n- **Nine oh:** b.\n" + general
           + f"## {t.app.APP_VERSION}\n- **Already here:** c.\n")
    appinfo.fetch_changelog = lambda repo, tag, timeout=10: log

    def dialog():
        a.show_update_notes()
        t.settle(0.5)
        return [w for w in a.about.winfo_children() if isinstance(w, t.app.ConfirmDialog)][-1]
    answer[0] = release(t, "9.1.0")
    check_for_update(t)
    d = dialog()
    said = d.body.cget("text")
    assert 0 <= said.find("Version 9.1.0") < said.find("Nine one") < said.find("Version 9.0.0") < said.find(
        "Nine oh"), said
    assert "Already here" not in said and said.count("General performance") == 1, said
    assert said.rstrip().endswith("improvements.") and d.body._textbox.yview()[1] == 1.0, "a short list fits"
    d.destroy()
    log = "".join(f"## 9.2.{n}\n" + "".join(f"- **Item {n}.{i}:** " + "a long line of words " * 4 + "\n"
                                             for i in range(8)) for n in range(9, -1, -1))
    answer[0] = release(t, "9.2.9")
    check_for_update(t)
    d = dialog()
    said = d.body.cget("text")
    assert "Item 0.0" in said and "Item 9.4" in said and "Item 9.5" not in said, "every version, 5 items each"
    assert d.body._textbox.yview()[1] < 0.5, "a long list scrolls"
    assert d.winfo_height() < a.winfo_height(), "the dialog stays a dialog"


def updated_from_older(t):
    t.write("settings.json", {"version": 1, "tour_seen": True, "last_version_seen": "1.6.0"})
    a = t.start()
    t.wait("What's new", lambda: a.about is not None and a.about.winfo_exists())
    said = a.about.notes._textbox.get("1.0", "end")
    for v in ("1.9.0", "1.8.0", "1.7.0"):
        assert f"Version {v}" in said, (v, said)
    assert said.index("Version 1.9.0") < said.index("Version 1.8.0") < said.index("Version 1.7.0")
    assert "Version 1.6.0" not in said and "Earlier versions" not in said, said
    assert said.count("General performance") == 1 and said.rstrip().endswith("improvements."), said
    a._persist()  # as at Quit
    saved = t.read("settings.json")
    assert saved["updated_from"] == "1.6.0" and saved["last_version_seen"] == t.app.APP_VERSION, saved


def same_list_in_about(t):
    a = t.start()
    t.settle(1.2)
    assert a.about is None, "What's new shows once"
    a.open_about()
    t.settle(0.3)
    said = a.about.notes._textbox.get("1.0", "end")
    assert 0 <= said.find("Version 1.9.0") < said.find("Version 1.7.0") < said.find("Earlier versions"), said
    assert said.find("1.6.0") > said.find("Earlier versions") and said.count("General performance") == 1, said


CHECKS["whats_new_after_update"] = (updated_from_older, same_list_in_about)


@check
def about_comes_forward_quietly(t):
    """About raises itself the app's own way, which test runs switch off."""
    a = t.start()
    raised = []
    t.app.raise_window = lambda win, focus=False: raised.append(win)
    a.open_about()
    t.settle(0.6)
    assert a.about in raised, raised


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
def newer_picture_stays(t):
    """Two readings of the same video: the first one's picture, arriving late, doesn't replace the second's."""
    import io
    from PIL import Image
    a = t.start()
    go, came, colour = threading.Event(), [], ["red"]

    def fetch(url):
        name = url.rsplit("/", 1)[1]
        if name == "red":
            go.wait(20)
        b = io.BytesIO()
        Image.new("RGB", (64, 36), name).save(b, "PNG")
        came.append(name)
        return b.getvalue()
    t.engine.fetch_thumbnail = fetch
    a._probe = lambda *_: {**info(1080), "duration": 600, "thumbnail": "https://i.example/" + colour[0]}
    shown = lambda: a._preview_img.convert("RGB").getpixel((a._preview_img.width // 2, a._preview_img.height // 2))
    a._set_url_text(URL)
    t.wait("the first details", lambda: a.info is not None)
    colour[0], old = "blue", a.info
    a._signin_changed()
    t.wait("the second picture", lambda: a.info is not old and a._preview_img is not None)
    go.set()
    t.wait("the first picture", lambda: "red" in came)
    t.settle(0.8)
    assert shown()[2] > 200 > shown()[0], f"the older picture replaced the newer one: {shown()}"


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
    held = Held.runs[0]
    t.quit(lambda: held.cleaned and not held.paused)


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
def engine_update_holds_work(t):
    """While the engine is updated, nothing that uses it starts: it starts by itself afterwards. Success only when
    a fresh Python can load the engine."""
    import appinfo
    t.engine.JobProcess = Held
    a = t.start()
    sys.prefix = os.path.join(t.data, ".venv")  # stands in for run.bat's .venv
    pip_may_end, loads, looked_up = threading.Event(), [True], []
    pips = fake_pip(t, pip_may_end)
    real_run = t.app.subprocess.run

    def fake_run(cmd, *args, **k):
        done = lambda code, out="", err="": t.app.subprocess.CompletedProcess(cmd, code, out, err)
        if len(cmd) > 2 and "yt_dlp" in str(cmd[2]):
            return done(0, "2099.1.1\n") if loads[0] else done(1, "", "ModuleNotFoundError: yt_dlp")
        return real_run(cmd, *args, **k)
    t.app.subprocess.run = fake_run

    def probe(token, url, playlist, cookies):
        looked_up.append(url)
        return info(720)
    a._probe = probe
    running = t.app.subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"],
                                     creationflags=0x08000000)
    a._probes[0] = running  # a lookup that is under way
    a._set_url_text(URL)
    a._last_text = URL
    a._update_engine()
    t.wait("pip", lambda: pips)
    assert appinfo.lock_setup(sys.prefix) is None, "run.bat could change .venv at the same time"
    t.add("one")
    t.settle(0.5)
    assert not Held.runs, "a download started during the update"
    t.wait("the running lookup to be stopped", lambda: running.poll() is not None, 10)
    t.settle(0.3)
    assert "Updating the engine" in a.p_state.cget("text"), "the download's line says why it waits"
    a._start_fetch()
    t.settle(1.0)
    assert not Held.runs and not looked_up, ("started during the update", len(Held.runs), looked_up)
    assert t.rows() == {"one": "queued"}
    assert "engine update" in a.p_state.cget("text"), a.p_state.cget("text")
    pip_may_end.set()
    t.wait("the download", lambda: len(Held.runs) == 1)
    t.wait("the lookup", lambda: looked_up == [URL])
    t.wait("success", lambda: a.engine_state == "updated")
    Held.runs[0].go.set()
    t.wait("it to finish", lambda: t.rows()["one"] == "done")

    # pip says fine, but the engine can't be loaded: said so, and run.bat is told to repair it.
    loads[0] = False
    a._update_engine()
    t.wait("the failure", lambda: a.engine_state in ("failed", "updated"))
    assert a.engine_state == "failed" and "no longer loads" in a.engine_detail()[0], (a.engine_state,
                                                                                    a.engine_detail())
    t.add("two")
    t.wait("work to go on", lambda: len(Held.runs) == 2)
    Held.runs[1].go.set()
    t.wait("it to finish", lambda: t.rows()["two"] == "done")

    # run.bat is setting up or updating: the app leaves .venv alone.
    held, ran = appinfo.lock_setup(sys.prefix), len(pips)
    a._update_engine()
    t.wait("it to give up", lambda: a.engine_state != "updating")
    appinfo.unlock_setup(held)
    assert a.engine_state == "failed" and len(pips) == ran and "another" in a.engine_detail()[0], (
        a.engine_state, len(pips), a.engine_detail())


def fake_pip(t, may_end):
    """pip as the app starts it (in a job object, so it ends with the app): waits for may_end, then succeeds."""
    started = []

    class Group:  # its job object, with nothing left in it unless a check says otherwise
        left = 0

        def end(self):
            pass

        def running(self):
            return self.left

    class Pip:
        returncode = 0
        group = Group()

        def poll(self):
            return 0

        def communicate(self, timeout=None):
            may_end.wait(30)
            return None, ""

    def start(cmd, **kw):
        assert "pip" in cmd, cmd
        started.append(cmd)
        fake_pip.last = Pip()
        return fake_pip.last
    t.app.winjob.start = start
    return started


@check
def engine_update_holds_on_to_pip(t):
    """pip is run only in a job object; the lock stays until everything it started is gone; a lookup of which
    something is still running means no update."""
    import appinfo

    a = t.start()
    sys.prefix = os.path.join(t.data, ".venv")
    may_end = threading.Event()
    may_end.set()
    pips = fake_pip(t, may_end)
    real_run = t.app.subprocess.run
    t.app.subprocess.run = lambda cmd, *args, **k: (
        t.app.subprocess.CompletedProcess(cmd, 0, "2099.1.1\n", "") if "yt_dlp" in str(cmd[2:3])
        else real_run(cmd, *args, **k))

    def update():
        a._update_engine()
        t.wait("the update to end", lambda: a.engine_state in ("updated", "failed"), 30)
        return a.engine_state, a.engine_detail()[0]

    start = t.app.winjob.start

    def refused(cmd, grouped=False, **kw):  # Windows gives it no job object
        assert grouped, "pip may run without one"
        raise OSError("no")
    t.app.winjob.start = refused
    state, said = update()
    assert state == "failed" and "safely" in said, (state, said)
    t.app.winjob.start = start

    # pip has ended, but something it started has not.
    a._set_engine("available")
    may_end.clear()
    a._update_engine()
    t.wait("pip", lambda: len(pips) == 1)
    fake_pip.last.group.left = 1
    may_end.set()
    t.settle(7.0)
    assert a.engine_state == "updating" and appinfo.lock_setup(sys.prefix) is None, (
        "let go while something pip started still ran", a.engine_state)
    fake_pip.last.group.left = 0
    t.wait("the update to end", lambda: a.engine_state == "updated", 20)

    class Lingering:  # the lookup's own process ended, what it started goes on
        class group:
            end = staticmethod(lambda: None)
            running = staticmethod(lambda: 1)

        def poll(self):
            return 0
    a._probes[0], ran = Lingering(), len(pips)
    state, said = update()
    assert state == "failed" and "lookup" in said and len(pips) == ran, (state, said, len(pips))
    a._probes.clear()

    # What pip started can't be ended at all: said so after a while, and nothing touches the engine until a restart.
    t.app.PIP_END = 1
    a._set_engine("available")
    may_end.clear()
    a._update_engine()
    t.wait("pip", lambda: len(pips) == ran + 1)
    fake_pip.last.group.left = 1
    may_end.set()
    t.wait("the update to give up", lambda: a.engine_state == "failed", 30)
    assert "start it again" in a.engine_detail()[0] and not a.engine_free.is_set(), a.engine_detail()
    assert appinfo.lock_setup(sys.prefix) is None, "the lock was given up"


@check
def engine_update_stops_rereading(t):
    """A video that is only being read again (same link) is stopped by the engine update too, and read afterwards;
    a lookup that is just starting waits."""
    a = t.start()
    sys.prefix = os.path.join(t.data, ".venv")
    pip_may_end, looked_up = threading.Event(), []
    pips = fake_pip(t, pip_may_end)
    real_run = t.app.subprocess.run
    t.app.subprocess.run = lambda cmd, *args, **k: (
        t.app.subprocess.CompletedProcess(cmd, 0, "2099.1.1\n", "") if "yt_dlp" in str(cmd[2:3])
        else real_run(cmd, *args, **k))
    a._set_url_text(URL)
    a._last_text = URL
    a._show_info(URL, info(720), None)
    a._lookup_url = URL

    def probe(token, url, playlist, cookies):
        looked_up.append(url)
        return info(720)
    real_probe, a._probe = a._probe, probe
    running = t.app.subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"],
                                     creationflags=0x08000000)
    a._probes[0] = running
    a._update_engine()
    t.wait("the re-read to be stopped", lambda: running.poll() is not None, 10)
    t.wait("pip", lambda: pips, 10)
    a._probes.clear()

    helpers, start_helper = [], t.engine.start_helper
    t.engine.start_helper = lambda *args, **k: helpers.append(args)
    a._held_lookup = False
    try:
        real_probe(a.fetch_token, URL, False, None)  # admitted just before the update began
        raise AssertionError("a lookup helper started during the update")
    except t.app._Superseded:
        pass
    t.engine.start_helper = start_helper
    assert not helpers and a._held_lookup, (helpers, a._held_lookup)
    assert not looked_up, looked_up
    pip_may_end.set()
    t.wait("the video to be read again", lambda: looked_up == [URL])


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
def same_video_other_link(t):
    """Another way to write the link to a video that is already waiting is the same download."""
    t.engine.JobProcess = Held
    t.start()
    a = t.a
    for link, rows in (("https://youtu.be/k3Lr9Q2vX0M", 1), ("https://www.youtube.com/watch?v=k3Lr9Q2vX0M", 1),
                       ("https://youtu.be/k3Lr9Q2vX0M?si=abc", 1), ("https://youtu.be/another1234", 2)):
        pasted(t, link)
        a._download()
        t.settle(0.2)
        assert len(a.rows) == rows, (link, a.p_state.cget("text"))


@check
def own_code(t):
    """Every download has a code of its own. It stays the same as long as there are files to go on with."""
    t.engine.JobProcess = Held
    a = t.start()
    pasted(t)
    a.title_var.set("one")
    a._download()
    a.title_var.set("two")
    a._download()
    t.wait("two running", lambda: list(t.rows().values()) == ["downloading"] * 2)
    code = {n: t.row(n).job.opts.tag for n in ("one", "two")}
    assert all(code.values()) and code["one"] != code["two"], code
    a._pause_row(t.row("one"))
    t.wait("it to pause", lambda: t.rows()["one"] == "paused")
    a._retry_row(t.row("one"), resume=True)
    assert t.row("one").job.opts.tag == code["one"], "Resume needs the files with its code"
    a._cancel_row(t.row("two"))
    t.wait("it to be cancelled", lambda: t.rows()["two"] == "cancelled")
    a._retry_row(t.row("two"))
    assert t.row("two").job.opts.tag not in ("", code["two"]), "its files are gone: a new download"
    # one of 1.9.0, without a code
    old = t.add("old")
    assert old.job.opts.tag == ""
    a._cancel_row(old)
    a._retry_row(old)
    assert t.row("old").job.opts.tag, "started again: nobody needs the old names"


@check
def failed_goes_on(t):
    """Step 1: a failed download keeps what it has, also when the app is closed."""
    t.engine.JobProcess = Held
    a = t.start()
    row = t.add("V", files=[t.path("V.f137.mp4")])
    row.job.opts.tag = "p0123456789ab"
    t.wait("it", lambda: row.status == "downloading")
    held = run("V")
    held.files.append(t.path("V.f140.m4a"))
    held.stop()
    held.finished = {"status": "error", "detail": "Lost the connection"}
    t.wait("it to fail", lambda: row.status == "error")
    assert a._save_queue() is True


def failed_goes_on_later(t):
    t.engine.JobProcess = Held
    a = t.start()
    files = [t.path("V.f137.mp4"), t.path("V.f140.m4a")]
    row = t.row("V")
    assert (row.status, row.job.files) == ("error", files), (row.status, row.job.files)
    a.ck_var.set("firefox")  # what the error asked for
    a._retry_row(row)
    t.wait("it to start again", lambda: Held.runs)
    job = Held.runs[0].job
    assert (job.files, job.opts.tag, job.opts.resumed) == (files, "p0123456789ab", True), job
    assert job.opts.cookies == "firefox", "Try again used the old sign-in"


CHECKS["failed_goes_on"] += (failed_goes_on_later,)


@check
def failed_leaves_nothing(t):
    """Removing a failed row removes its unfinished files, and nothing else."""
    part, other = t.path("V [k3Lr9Q2vX0M p0123456789ab].mp4"), t.path("Someone else.mp4.part")
    for p in (part + ".part", other):
        open(p, "w").close()
    t.write("queue.json", {"version": 1, "rows": [{"key": "0" * 32, "url": URL, "title": "V", "opts": {
        "out_dir": t.data, "tag": "p0123456789ab"}, "status": "error", "detail": "x", "files": [part]}]})
    t.start()
    t.a._clear_finished()
    t.settle(0.3)
    assert t.rows() == {"V": "error"} and os.path.exists(part + ".part")
    t.a._remove_row(t.row("V"))
    t.wait("its file to go", lambda: not os.path.exists(part + ".part"), 5)
    assert not t.rows() and os.path.exists(other)


@check
def try_again_after_cancel(t):
    """Try again right after Cancel starts when the clean-up is done, not in the middle of it."""
    t.engine.JobProcess = Held
    t.write("queue.json", {"version": 1, "rows": [{"key": "0" * 32, "url": URL, "title": "V", "opts": {
        "out_dir": t.data, "tag": "p0123456789ab"}, "status": "paused", "files": [t.path("V.mp4")]}]})
    a, go = t.start(), threading.Event()
    Held.cleanup = lambda self: go.wait(20) and []
    a._cancel_row(t.row("V"))
    a._retry_row(t.row("V"))
    t.settle(0.6)
    assert t.rows() == {"V": "queued"} and not Held.runs, "started while its old files were being removed"
    go.set()
    t.wait("it to start", lambda: Held.runs, 5)


@check
def cannot_be_stopped(t):
    """A download that Windows can't end says so, still counts as running, and can be cancelled once more; also when it
    started so recently that its row still says "queued"."""
    t.engine.JobProcess = Held
    a = t.start()
    real = Held.stop
    for title, status in (("V", "downloading"), ("W", "queued")):
        row = t.add(title)
        if status == "queued":
            end = time.time() + 10
            while not any(r.job.title == title for r in Held.runs) and time.time() < end:
                time.sleep(0.02)  # the window doesn't get to its events
        else:
            t.wait("it", lambda: row.status == status)
        assert row.status == status
        go = threading.Event()
        Held.stop = lambda self, pause=False: not go.wait(10)
        a._cancel_row(row)
        t.settle()
        assert row.status in t.app.ACTIVE and row.pct.cget("text") == "Stopping…", (row.status, row.pct.cget("text"))
        go.set()
        t.wait("the row to say so", lambda: "couldn't be stopped" in row.msg.cget("text"), 5)
        assert row in a._busy_rows(), "Quit wouldn't mention it"
        Held.stop = real
        a._cancel_row(row)
        t.wait("it to be cancelled", lambda: row.status == "cancelled", 5)
        assert not row.msg.winfo_manager(), row.msg.cget("text")


@check
def cannot_be_stopped_at_quit(t):
    """Cancelled, but it doesn't stop before the app ends: its unfinished files are remembered, and go next time."""
    import app
    app.QUIT_WAIT = 1
    t.engine.JobProcess = Held
    part = t.path("V [k3Lr9Q2vX0M p0123456789ab].f137.mp4")
    open(part + ".part", "w").close()
    a = t.start()
    row = t.add("V", files=[part])
    row.job.opts.tag = "p0123456789ab"
    t.wait("it", lambda: row.status == "downloading")
    Held.stop = lambda self, pause=False: time.sleep(20)
    a._cancel_row(row)
    t.quit()


def goes_next_time(t):
    saved = t.read("queue.json")["rows"]
    assert [(r["status"], len(r["files"])) for r in saved] == [("cancelled", 1)], saved
    t.start()
    t.wait("its file to go", lambda: not os.path.exists(t.path("V [k3Lr9Q2vX0M p0123456789ab].f137.mp4.part")), 5)
    assert t.rows() == {"V": "cancelled"}


CHECKS["cannot_be_stopped_at_quit"] += (goes_next_time,)


@check
def resume_then_cancel(t):
    """Cancel removes a paused download's unfinished file, also while it waits to go on."""
    part = t.path("V - 1080p [k3Lr9Q2vX0M p0123456789ab].f137.mp4")  # the video of URL
    other = t.path("Someone else.mp4.part")
    for p in (part + ".part", other):
        open(p, "w").close()
    t.write("queue.json", {"version": 1, "rows": [{"key": "ab", "url": URL, "title": "V", "status": "paused",
                                                   "opts": {"out_dir": t.data, "tag": "p0123456789ab"},
                                                   "progress": 0.4, "files": [part]}]})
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
def old_ones_start_over(t):
    """Unfinished downloads of 1.9.0 have no code: they begin again under a new one, a paused one still paused. What
    they left is removed, except what another row names too."""
    alone, shared = t.path("V [k3Lr9Q2vX0M].f137.mp4"), t.path("W [k3Lr9Q2vX0M].f137.mp4")
    for p in (alone + ".part", shared + ".part"):
        open(p, "w").close()
    t.write("queue.json", {"version": 1, "rows": [
        {"url": URL, "title": title, "status": "paused", "progress": 0.4, "files": [f], "opts": {"out_dir": t.data}}
        for title, f in (("V", alone), ("W", shared), ("X", shared))]})
    a = t.start()
    assert not os.path.exists(alone + ".part") and os.path.exists(shared + ".part"), os.listdir(t.data)
    jobs = [r.job for r in a.rows.values()]
    assert len({j.opts.tag for j in jobs}) == 3 and all(j.opts.tag and not j.files for j in jobs), jobs
    assert [(r.status, r.progress) for r in a.rows.values()] == [("paused", 0)] * 3
    t.engine.JobProcess = Held
    a._retry_row(t.row("V"), resume=True)
    t.wait("it", lambda: t.rows()["V"] == "downloading")


@check
def in_use_files_are_remembered(t):
    """A cancelled download whose file another program holds: its name is kept, and it goes at the next start."""
    part = t.path("V [k3Lr9Q2vX0M p0123456789ab].f137.mp4")
    row = {"url": URL, "title": "V", "status": "paused", "progress": 0.4, "files": [part],
           "opts": {"out_dir": t.data, "tag": "p0123456789ab"}}
    t.write("queue.json", {"version": 1, "rows": [row]})
    t.engine.CLEANUP_WAIT = 0.5
    a = t.start()
    with open(part + ".part", "w"):  # Windows doesn't remove a file that is open here
        a._cancel_row(t.row("V"))
        assert a._save_queue() and t.read("queue.json")["rows"][0]["files"] == [part], "forgotten before it was gone"
        t.row("V").cleaning.join(5)
        assert a._save_queue() and t.read("queue.json")["rows"][0]["files"] == [part], "forgotten"


def gone_next_time(t):
    a = t.start()
    t.wait("it to go", lambda: not [n for n in os.listdir(t.data) if n.endswith(".part")], 5)
    t.wait("its name to go", lambda: t.row("V").job.files == [], 5)
    assert t.rows() == {"V": "cancelled"}


CHECKS["in_use_files_are_remembered"] += (gone_next_time,)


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


@check
def damaged_entries(t):
    """Damaged entries in a list that can be read otherwise. Without a link: kept in queue.json.bad. With a link, but
    options the app can't have written: shown as failed, never started, and saved again exactly as they were."""
    good = {"key": "0" * 32, "url": URL, "title": "good", "opts": {"out_dir": t.data}, "status": "done",
            "progress": 1, "detail": "Done"}
    opts = good["opts"]
    bad = [{**good, "status": "queued", **x} for x in ({"url": 5}, {"url": None}, {"url": "C:/Users"})]
    bad += ["text", None, [1]]
    odd = [{**good, "key": f"{i:032x}", "title": f"odd {i}", "status": "queued", "opts": x} for i, x in enumerate((
        None, {}, *({**opts, **x} for x in (
            {"mode": 3}, {"mode": "both"}, {"sub_langs": "en"}, {"sub_langs": ["../x"]}, {"tag": "*"}, {"playlist": "no"},
            {"playlist": True}, {"mode": "audio", "audio_format": "exe"}, {"quality": "9999p"}, {"codec": "x"},
            {"audio_bitrate": "9"}, {"cookies": "nobody"}, {"merge": "exe"}, {"format_id": "best/[x]"}, {"height": -1},
            {"parts": ["12"]}, {"parts": [[1, 2, 3]]}, {"parts": [["1", "5"]]}, {"parts": [[5, 1]]},
            {"parts": [[-3, 5]]}, {"parts": [[1, 5], [3, 9]]}, {"parts": [[1, 1.2]]},
            {"parts": [[20 * i, 20 * i + 5] for i in range(11)]}))), start=16)]
    fine = [{**good, "key": "1" * 32, "title": "waiting", "status": "queued", "files": [1, None], "size": 7,
             "progress": "x", "duration": "long", "thumb": 3, "filepath": 9, "stage": [], "detail": None,
             "opts": {**opts, "parts": [[1, 5.5], [7, 12.345]], "format_id": "137+140", "height": 1080}},
            {**good, "key": "../../x", "title": "from the future", "status": "sleeping"},
            {**good, "title": "same key"}, {**good, "key": "2" * 32, "title": "old playlist",
                                            "opts": {**opts, "playlist": True}}]
    t.engine.JobProcess = Held
    t.write("queue.json", {"version": 1, "rows": [good] + bad + odd + fine})
    a = t.start()
    t.wait("the one that waits", lambda: Held.runs)
    t.settle(0.6)
    assert [r.job.title for r in Held.runs] == ["waiting"], [r.job.title for r in Held.runs]
    assert t.rows() == {"good": "done", **{e["title"]: "error" for e in odd}, "waiting": "downloading",
                        "from the future": "error", "same key": "done", "old playlist": "done"}, t.rows()
    assert t.row("waiting").job.files == [] and "Try again" in t.row("from the future").detail_text
    assert len({r.key for r in a.rows.values()}) == len(a.rows) and all(len(r.key) == 32 for r in a.rows.values())
    assert t.read("queue.json.bad")["rows"] == bad
    assert a._save_queue()
    saved = t.read("queue.json")["rows"]
    assert len(saved) == 5 + len(odd) and [e for e in saved if e["title"].startswith("odd")] == odd
    n = len(a.rows)
    a._retry_row(t.row("odd 20"))
    assert len(a.rows) == n and a._url_text() == URL, "started with options nobody chose"
    a._remove_row(t.row("odd 20"))
    assert a._save_queue() and len(t.read("queue.json")["rows"]) == 4 + len(odd)


def damaged_entries_again(t):
    """What can't be set aside stays in the list; a whole damaged file from before is kept too."""
    data = t.read("queue.json")
    assert len([e for e in data["rows"] if e["title"].startswith("odd")]) > 20
    data["rows"].append({"url": 5})
    t.write("queue.json", data)
    t.write("queue.json.bad", "half a fi")
    os.mkdir(t.path("queue.json.bad.tmp"))
    t.engine.JobProcess = Held
    a = t.start()
    assert a._save_queue() and {"url": 5} in t.read("queue.json")["rows"]
    os.rmdir(t.path("queue.json.bad.tmp"))
    a._set_entries_aside([{"url": 5}])
    assert t.read("queue.json.bad")["rows"] == [{"url": 5}]
    with open(t.path("queue.json.bad.old"), encoding="utf-8") as f:
        assert f.read() == "half a fi"


CHECKS["damaged_entries"] += (damaged_entries_again,)


def saved_rows(t, *statuses):
    """A list from the last time, oldest first, titled r0, r1, …"""
    return [{"key": f"{i:032x}", "url": URL + str(i), "title": f"r{i}", "opts": {"out_dir": t.data}, "status": s,
             "progress": 1, "detail": "x", "files": [t.path(f"r{i}.mp4")] if s in ("paused", "error") else []}
            for i, s in enumerate(statuses)]


@check
def copied_entry(t):
    """The same code twice in the list: the second download gets one of its own, starts from zero, and never touches
    the first one's files."""
    part = t.path("V [k3Lr9Q2vX0M p0123456789ab].f137.mp4")
    open(part + ".part", "w").close()
    row = {"url": URL, "status": "paused", "progress": 0.4, "files": [part],
           "opts": {"out_dir": t.data, "tag": "p0123456789ab"}}
    t.write("queue.json", {"version": 1, "rows": [{**row, "key": "1" * 32, "title": "first"},
                                                  {**row, "key": "2" * 32, "title": "second"}]})
    a = t.start()
    first, second = t.row("first").job, t.row("second").job
    assert first.opts.tag == "p0123456789ab" and first.files == [part]
    assert second.opts.tag not in ("", first.opts.tag) and second.files == [], second
    a._cancel_row(t.row("second"))
    t.wait("its clean-up", lambda: not any(x.is_alive() for x in a._stopping))
    assert os.path.exists(part + ".part"), "it removed the first one's file"
    a._cancel_row(t.row("first"))
    t.wait("the first one's clean-up", lambda: not os.path.exists(part + ".part"), 5)


@check
def list_in_use(t):
    """Another program has queue.json open as the app starts: said so, never replaced, and there as soon as it can be
    read."""
    import app
    import ctypes
    app.SAVE_AGAIN = 1
    t.engine.JobProcess = Held
    t.write("queue.json", {"version": 1, "rows": saved_rows(t, "done", "queued", "queued", "queued")})
    before = t.read("queue.json")
    k32 = ctypes.WinDLL("kernel32")
    k32.CreateFileW.restype = ctypes.c_void_p
    held = k32.CreateFileW(ctypes.c_wchar_p(t.path("queue.json")), 0x80000000, 0, None, 3, 0, None)  # shared with nobody
    assert held not in (None, ctypes.c_void_p(-1).value)
    a = t.start()
    t.settle()
    assert t.rows() == {} and a.save_lbl.winfo_ismapped() and "can't be opened" in a.save_lbl.cget("text")
    for i in (1, 2):  # two of those waiting in it, added again: one is finished by then, one still going on
        job = t.engine.Job(a.next_id, URL + str(i), t.engine.Options(out_dir=t.data), title=f"new {i}",
                           cancel=threading.Event())
        a._enqueue(job)
    t.wait("both", lambda: len(Held.runs) == 2)
    run("new 1").go.set()
    t.wait("the first", lambda: t.rows()["new 1"] == "done")
    k32.CloseHandle(ctypes.c_void_p(held))
    assert t.read("queue.json") == before and not os.path.exists(t.path("queue.json.bad"))
    t.wait("the old list, by itself", lambda: len(t.rows()) == 6, 5)
    t.wait("the waiting one", lambda: t.rows() == {"new 1": "done", "new 2": "downloading", "r0": "done", "r1": "paused",
                                                   "r2": "paused", "r3": "downloading"}, 5)
    t.settle()
    assert not a.save_lbl.winfo_ismapped() and "again in the meantime" in t.row("r1").msg.cget("text")
    assert a._save_queue()
    assert [r["title"] for r in t.read("queue.json")["rows"]] == ["r0", "r1", "r2", "r3", "new 1", "new 2"]


@check
def opened_later_by_itself(t):
    """The same with nobody touching the app: the list appears."""
    import app
    app.SAVE_AGAIN = 1
    t.engine.JobProcess = Held
    t.write("queue.json", {"version": 1, "rows": saved_rows(t, "done")})
    real, app.QUEUE_PATH = app.QUEUE_PATH, t.data  # a folder can't be read as a file
    t.start()
    t.settle()
    assert t.rows() == {}
    app.QUEUE_PATH = real
    t.wait("it", lambda: t.rows() == {"r0": "done"}, 5)


@check
def limit_keeps_unfinished(t):
    """Only finished, failed and cancelled rows count towards the limit; the others are kept, however old."""
    import app
    t.engine.JobProcess = Held
    app.QUEUE_MAX = 3
    rows = saved_rows(t, "paused", "queued", "error", "done", "cancelled", "done", "error")
    t.write("queue.json", {"version": 1, "rows": rows})
    a = t.start()
    assert list(t.rows()) == ["r0", "r1", "r4", "r5", "r6"], t.rows()
    t.wait("the waiting one", lambda: t.rows()["r1"] == "downloading")
    row = t.add("new")
    t.wait("it", lambda: row.status == "downloading")
    run("new").go.set()
    t.wait("it to finish", lambda: row.status == "done")
    app.QUEUE_MAX = 1
    assert a._save_queue()
    assert [r["title"] for r in t.read("queue.json")["rows"]] == ["r0", "r1", "new"]
    assert t.row("r6").job.files == [], "nothing could remove its files any more"


@check
def saving_fails(t):
    """The list can't be saved: the window says so until it can, and Quit and Restart to update ask first."""
    t.engine.JobProcess = Held
    a = t.start()
    t.add("V")
    a._save_queue()
    before = t.read("queue.json")
    os.mkdir(t.path("queue.json.tmp"))  # what is written there now can't be
    assert a._save_queue() is False
    t.settle()
    assert a.save_lbl.winfo_ismapped() and "can't be saved" in a.save_lbl.cget("text")
    assert a._queue_save, "it isn't tried again"
    left = []
    t.app.os._exit = lambda code: left.append(1)
    a.destroy = lambda: None
    a._on_close()
    a._quit_dialog.confirm_btn.invoke()  # it is still running: Quit
    ask = a._quit_dialog
    assert not left and "isn't saved" in ask.winfo_children()[0].winfo_children()[0].cget("text")
    a._on_close()
    assert a._quit_dialog is ask, "asked twice"
    ask.destroy()  # Esc or its ×
    t.wait("it to go on", lambda: t.rows()["V"] == "downloading")
    assert not left
    a._quit_now()
    a._quit_dialog.confirm_btn.invoke()
    assert left == [1], "Quit anyway asked again"
    a._carry_on()
    assert t.read("queue.json") == before
    os.rmdir(t.path("queue.json.tmp"))
    assert a._save_queue() is True
    t.settle()
    assert not a.save_lbl.winfo_ismapped()


@check
def fails_only_at_the_end(t):
    """The list could be saved until Quit stopped the downloads: the last save is the one that counts."""
    t.engine.JobProcess = Held
    a = t.start()
    t.add("V")
    t.wait("it", lambda: t.rows()["V"] == "downloading")
    assert a._save_queue()
    left, real = [], a._stop_everything
    t.app.os._exit = lambda code: left.append(1)
    a.destroy = lambda: None

    def stop():
        real()
        os.mkdir(t.path("queue.json.tmp"))
    a._stop_everything = stop
    a._quit_now()
    assert not left and a._quit_dialog.winfo_exists(), "left without its last state"
    os.rmdir(t.path("queue.json.tmp"))
    a._quit_dialog.keep_btn.invoke()
    t.wait("it to go on", lambda: t.rows()["V"] == "downloading")
    a._stop_everything = real
    a._quit_now()
    assert left == [1] and t.read("queue.json")["rows"][0]["status"] == "paused"


def not_saved_at_quit(t, *titles):
    """Quit with a list that can't be saved, and the question about it open."""
    import app
    app.QUIT_WAIT = 1
    t.engine.JobProcess = Held
    a = t.start()
    left = []
    t.app.os._exit = lambda code: left.append(1)
    a.destroy = lambda: None
    for title in titles:
        t.add(title)
    t.wait("them", lambda: list(t.rows().values()) == ["downloading"] * len(titles))
    os.mkdir(t.path("queue.json.tmp"))
    return a, left


@check
def keep_open_while_stopping(t):
    """Keep it open while downloads still haven't stopped: they are shown as running, and when they do stop, one that
    Quit wanted to stop goes on, and one that was cancelled or paused by hand doesn't."""
    a, left = not_saved_at_quit(t, "V", "W")
    real = Held.stop

    def slow(self, pause=False):
        self.paused, self.stopped = pause, True  # as asked, but it goes on for now
    Held.stop = slow
    a._cancel_row(t.row("W"))
    a._quit_now()
    a._quit_dialog.keep_btn.invoke()
    assert not left and t.rows() == {"V": "downloading", "W": "downloading"}, t.rows()
    assert len(a._busy_rows()) == 2, "Quit wouldn't mention them"
    first = run("V")
    for title in "VW":
        run(title).go.set()
    t.wait("V to go on", lambda: run("V") is not first and t.rows() == {"V": "downloading", "W": "cancelled"}, 5)
    # again, and this time it is paused by hand after that
    a._quit_now()
    a._quit_dialog.keep_btn.invoke()
    second = run("V")
    a._pause_row(t.row("V"))
    second.go.set()
    t.wait("the pause", lambda: t.rows()["V"] == "paused", 5)
    t.settle()
    assert run("V") is second and t.rows()["V"] == "paused", "it went on although it was paused"
    # and once more, paused by hand just before Quit
    a._retry_row(t.row("V"), resume=True)
    t.wait("it", lambda: t.rows()["V"] == "downloading")
    third = run("V")
    a._pause_row(t.row("V"))
    a._quit_now()
    a._quit_dialog.keep_btn.invoke()
    third.go.set()
    t.wait("the pause", lambda: t.rows()["V"] == "paused", 5)
    t.settle()
    assert run("V") is third and t.rows()["V"] == "paused", "it went on although it was paused"
    Held.stop = real


@check
def stopped_just_before_quit(t):
    """A Pause that is through between the last look and Quit, and one that ends while the question is open: both keep
    their true state."""
    a, left = not_saved_at_quit(t, "V", "W")
    look = a._poll_once

    def last_look():
        look()
        a._poll_once = look
        real(run("V"), pause=True)
        time.sleep(0.4)  # its thread is done, the window doesn't know
    a._poll_once = last_look
    Held.stop, real = lambda self, pause=False: None, Held.stop
    a._quit_now()
    assert t.row("V").status == "paused", t.rows()
    run("W").finished = {"status": "done", "detail": "Done"}
    run("W").go.set()
    time.sleep(0.3)
    Held.stop = real
    a._quit_dialog.keep_btn.invoke()
    t.settle()
    assert t.rows() == {"V": "paused", "W": "done"} and len(Held.runs) == 2, (t.rows(), len(Held.runs))


@check
def question_fails(t):
    """The question about the unsaved list can't be shown: the app doesn't close by itself. A second Quit ends it."""
    a, left = not_saved_at_quit(t, "V")
    t.expect("made to fail", 5)  # asking, and drawing the row four times

    def broken(*_, **k):
        raise RuntimeError("made to fail")
    t.app.ConfirmDialog = broken
    t.app.Row._paint, paint = broken, t.app.Row._paint
    a._quit_now()
    t.app.Row._paint = paint
    assert not left, "closed with an unsaved list and no question"
    t.wait("it to go on", lambda: len(Held.runs) == 2 and t.rows()["V"] == "downloading")
    a._quit_now()
    assert left == [1], "the window can't be closed any more"


@check
def other_pictures_stay(t):
    """Only the app's own pictures are removed from the "thumbs" folder, and only when the list was saved."""
    os.mkdir(t.path("thumbs"))
    names = ("holiday.jpg", "0123.jpg", "f" * 32 + ".png", "e" * 32 + ".jpg")
    for n in names:
        open(t.path("thumbs/" + n), "w").close()
    a = t.start()
    os.mkdir(t.path("queue.json.tmp"))
    a._save_queue()
    assert sorted(os.listdir(t.path("thumbs"))) == sorted(names), "removed although the list wasn't saved"
    os.rmdir(t.path("queue.json.tmp"))
    a._save_queue()
    assert sorted(os.listdir(t.path("thumbs"))) == sorted(names[:3]), os.listdir(t.path("thumbs"))


@check
def long_list(t):
    """300 rows on a screen at 150%: only a page of them is made at once, all can be reached, all are drawn."""
    import customtkinter as ctk
    ctk.set_widget_scaling(1.5)
    t.write("queue.json", {"version": 1, "rows": saved_rows(t, *(["paused"] + ["done", "error", "cancelled"] * 100)[:300])})
    a = t.start()
    page = getattr(t.app, "PAGE", 300)

    def on(w):  # in the list; drawing every page would take too long here
        return bool(w.winfo_manager())

    def shown():
        return [r.job.title for r in sorted(filter(on, a.rows.values()), key=lambda r: r.grid_info()["row"])]
    t.settle(1)
    assert a.list.winfo_height() == a.list.winfo_reqheight() < 32767, a.list.winfo_reqheight()
    assert sum(1 for r in a.rows.values() if r.built) == page
    seen, where = shown(), []
    while on(a.pager_end["older"]):
        where.append(a.pager_end["where"].cget("text"))
        a.pager_end["older"].invoke()
        seen += shown()
        assert on(a.pager_top["newer"])
    assert seen == [f"r{i}" for i in range(299, -1, -1)], seen
    assert where[0] == f"1 to {page} of 300", where
    for b in a.tab_btns.values():
        assert b.cget("text") in ("All 300", "Active 1", "Queued", "Finished 100"), b.cget("text")
    a.pager_top["newer"].invoke()
    assert a._page == 300 // page - 2
    a._set_tab("Active")
    assert shown() == ["r0"] and not on(a.pager_end["box"]) and not on(a.pager_top["box"])
    a._set_tab("Finished")
    a.pager_end["older"].invoke()
    t.engine.JobProcess = Held
    a._set_tab("All")
    a.pager_end["older"].invoke()
    t.add("new")
    assert a._page == 0 and shown()[0] == "new" and len(shown()) == page, "a new download is at the top"
    a._set_tab("Finished")
    a._turn_page(1)
    a._clear_finished()
    assert on(a.empty) and not shown() and not on(a.clear_btn)
    assert a.tab_btns["All"].cget("text") == "All 201", a.tab_btns["All"].cget("text")


@check
def thousand_in_a_session(t):
    t.engine.JobProcess = Held
    a = t.start()
    a._grid_counter = 5  # 1.9.0 counted down from 1000 and failed at the end
    a._set_tab("Finished")  # so that no row has to be drawn
    a.jobq.put = lambda job: None
    for i in range(1005):
        t.add(str(i))
    a._set_tab("All")
    t.settle()
    assert a.tab_btns["All"].cget("text") == "All 1005" and t.row("1004").winfo_ismapped()


@check
def clear_only_finished(t):
    """Clear finished leaves failed and cancelled rows, with their links, and is there only when it can do something."""
    t.write("queue.json", {"version": 1, "rows": saved_rows(t, "error", "cancelled", "paused")})
    a = t.start()
    t.settle()
    assert not a.clear_btn.winfo_ismapped(), "nothing to clear"
    row = t.row("r1")
    row.update_state(status="done", detail="Done")
    a._refresh_tabs()
    t.settle()
    assert a.clear_btn.winfo_ismapped()
    a.clear_btn.invoke()
    t.settle()
    assert t.rows() == {"r0": "error", "r2": "paused"} and not a.clear_btn.winfo_ismapped(), t.rows()


@check
def finished_says_what(t):
    """A finished row names the version that was made, not the one that was asked for."""
    t.engine.JobProcess = Held
    a = t.start()
    opts = t.engine.Options(out_dir=t.data, format_id="137+140", merge="mp4", height=1080, family="H.264")
    row = a._enqueue(t.engine.Job(a.next_id, URL, opts, title="V", cancel=threading.Event()))
    t.wait("it", lambda: row.status == "downloading")
    assert "1080p" in row.meta.cget("text")
    run("V").finished = {"status": "done", "detail": "Done · 720p60 VP9 · 80 MB", "size": "80 MB",
                         "filepath": t.path("V.webm")}
    run("V").go.set()
    t.wait("the end", lambda: row.status == "done")
    said = row.meta.cget("text")
    assert "720p60" in said and "VP9" in said and "1080p" not in said and "MP4" not in said, said
    assert a._save_queue()


def finished_says_what_later(t):
    t.start()
    t.settle()
    assert "720p60" in t.row("V").meta.cget("text")


CHECKS["finished_says_what"] += (finished_says_what_later,)


@check
def note_on_finished(t):
    """One sentence about a finished download is shown on its row, and is still there the next time."""
    t.engine.JobProcess = Held
    a = t.start()
    row = t.add("V")
    t.wait("it", lambda: row.status == "downloading")
    run("V").finished = {"status": "done", "detail": "Done · 720p", "note": "1080p wasn't available any more, so this is 720p."}
    run("V").go.set()
    t.wait("it to finish", lambda: row.status == "done")
    t.settle(0.2)
    assert row.msg.winfo_ismapped() and "so this is 720p." in row.msg.cget("text"), row.msg.cget("text")
    assert a._save_queue()


def note_stays(t):
    t.start()
    t.settle(0.3)
    row = t.row("V")
    assert row.note and "so this is 720p." in row.msg.cget("text")


CHECKS["note_on_finished"] += (note_stays,)


def damaged(broken):
    def step(t):
        if os.path.exists(t.path("queue.json.bad")):  # from the step before
            os.remove(t.path("queue.json.bad"))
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
                                                    '{"rows": 5}', '{"rows": "broken"}', '{"rows": false}', '{"rows": 0}',
                                                    '{"rows": ""}', '{"rows": null}', '{"rows": {}}', '{"version": 1}', "{}", "null",
                                                    "مقابلة", ""))


@check
def good_list_is_not_set_aside(t):
    """An empty list is a good one: no copy of it is made, and none when there is no list yet."""
    t.start()
    t.settle(0.2)
    assert t.a._save_queue() and not os.path.exists(t.path("queue.json.bad"))


def empty_list_again(t):
    assert t.read("queue.json")["rows"] == []
    t.start()
    t.settle(0.2)
    assert t.a._save_queue() and not os.path.exists(t.path("queue.json.bad"))


CHECKS["good_list_is_not_set_aside"] += (empty_list_again,)


@check
def quit_question(t):
    """The question at Quit says what really happens then: what loads is paused, what is just being put together and
    parts of a video start again from the beginning (how they end: the check "quit" and its second step)."""
    t.engine.JobProcess = Held
    a = t.start()
    a.jobq.put = lambda *x, **k: None  # nothing runs: only their states count here
    rows = [t.add(x) for x in ("A", "B مقابلة", "C", "D")]
    rows[3].job.opts.parts = [[1, 2]]
    again = "when you open YT Downloader again."
    for states, words in (
            ("downloading", f"1 download is still running. If you quit now, it is paused, and you can resume {again} "),
            ("downloading downloading", f"2 downloads are still running. If you quit now, they are paused, and you can resume {again} "),
            ("processing", f"1 download is still running. It is just being finished. If you quit now, it starts again from the beginning {again} "),
            ("processing processing", "2 downloads are still running. They are just being finished. If you quit now, they start again "
                                      f"from the beginning {again} "),
            ("downloading processing", f"2 downloads are still running. If you quit now, 1 is paused, and you can resume {again} "
                                       "The other one starts again from the beginning. "),
            ("downloading processing downloading processing",
             f"4 downloads are still running. If you quit now, 2 are paused, and you can resume {again} The other 2 start again from the beginning. "),
            ("queued queued queued downloading", "1 download is still running. If you quit now, it starts again from the beginning " + again + " "),
            ("queued queued processing downloading", f"2 downloads are still running. If you quit now, they start again from the beginning {again} ")):
        for row, status in zip(rows, states.split() + ["queued"] * 4):
            row.update_state(status=status)
        a._on_close()
        said = a._quit_dialog.body.cget("text")
        assert said == words + "Your list and the downloads waiting in it are kept.", (states, said)
        a._quit_dialog.keep_btn.invoke()
        for row in rows:
            row.update_state(status="queued")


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
def held_lookup_once(t):
    """A lookup held for an engine update, let go while the box's newest text still waits for its own: one lookup.
    And a new sign-in disowns the answer that is on its way at once."""
    a = t.start()
    seen = []

    def probe(token, url, *_):
        seen.append(url)
        return {**info(1080), "duration": 600}
    a._probe = probe
    a.engine_free.clear()
    a._set_url_text(URL)
    t.settle(1.0)
    assert not seen, seen
    a._set_url_text(URL + "b")
    t.settle(0.2)  # seen in the box: its own lookup is half a second away
    a._release_engine()
    t.settle(1.5)
    assert seen == [URL + "b"], f"looked up {seen}"
    token = a.fetch_token
    a._signin_changed()
    assert a.fetch_token != token, "the answer for the old sign-in could still be shown"


@check
def refused_links(t):
    """What the engine turns away before a lookup is turned away here: channels, profiles and playlists."""
    a = t.start()
    assert a._link_problem("https://www.youtube.com/@someone") == t.engine.MANY_VIDEOS
    assert a._link_problem("https://www.youtube.com/playlist?list=PLx") == t.app.NO_PLAYLISTS
    assert a._link_problem("https://www.tiktok.com/@someone") == t.engine.MANY_VIDEOS
    assert a._link_problem(URL) is None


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
    t.row("paused").job.opts.tag = "p0123456789ab"  # as every new download has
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
    t.quit()  # before the window hears of it


def reopened(t):
    """Step 2: everything is as it was; nothing that was running is lost."""
    t.engine.JobProcess = Held
    a = t.start()
    assert t.rows() == {"paused": "paused", "finishing": "queued", "waiting": "queued", "done": "done",
                        "failed": "error", "just finished": "done"}, t.rows()
    assert t.row("done").filepath == t.path("d.mp4") and t.row("failed").detail_text == "Private video"
    assert t.row("paused").job.files == [t.path("p.mp4")], "Cancel could not clean up any more"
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
def quit_in_spite_of_errors(t):
    """Step 1: things go wrong during Quit. The app ends all the same, and the list is saved first."""
    t.engine.JobProcess = Held
    a = t.start()
    t.expect("made to fail", 4)  # stopping, the lookups, the settings, the window
    t.add("V")
    t.wait("it", lambda: t.rows()["V"] == "downloading")

    def broken(*_, **k):
        raise RuntimeError("made to fail")
    a._kill_probes = a._persist = a.destroy = a._poll_once = broken
    a._stop_everything = broken if hasattr(a, "_stop_everything") else None
    t.quit()


def saved_in_spite_of_errors(t):
    assert [(r["title"], r["status"]) for r in t.read("queue.json")["rows"]] == [("V", "queued")]


CHECKS["quit_in_spite_of_errors"] += (saved_in_spite_of_errors,)


@check
def quit_in_time(t):
    """Step 1: two downloads and a clean-up that don't come to an end. Quit waits for all of them together."""
    t.engine.JobProcess = Held
    a = t.start()
    t.add("a"), t.add("b")
    t.wait("two running", lambda: list(t.rows().values()) == ["downloading"] * 2)
    Held.stop = lambda self, pause=False: time.sleep(40)
    a._stop_in_background(lambda: time.sleep(40))
    t.write("began.json", time.time())
    t.quit()


def quit_was_in_time(t):
    took = os.path.getmtime(t.path("queue.json")) - t.read("began.json")
    assert 0 < took < 12, f"Quit took {took:.1f} s"
    assert [r["status"] for r in t.read("queue.json")["rows"]] == ["paused", "paused"]


CHECKS["quit_in_time"] += (quit_was_in_time,)


@check
def one_window(t):
    """A second start shows the window that is open and ends. A crashed or closing one is never in the way."""
    import app
    started = []
    code = (f"import sys; sys.path[:0] = {[HERE, os.path.dirname(app.__file__)]!r}; import app, check_app; "
            "check_app.no_clipboard(app); app.main()")

    def start(data=t.data):
        env = dict(os.environ, YTDL_TEST_DATA_DIR=data)
        started.append(subprocess.Popen([sys.executable, "-c", code], env=env, creationflags=0x08000000))
        return started[-1]

    def log():
        try:
            with open(t.path("YT Downloader.log"), encoding="utf-8") as f:
                return f.read()
        except OSError:
            return ""

    def until(what, true, sec=30):
        end = time.time() + sec
        while not true():
            assert time.time() < end, f"waited {sec} s: {what}\n{log()}"
            time.sleep(0.05)
    t.write("settings.json", {"version": 1, "tour_seen": True, "last_version_seen": "999.0.0"})
    t.write("queue.json", {"version": 1, "rows": saved_rows(t, "done")})
    try:
        first = start()
        until("the first window", lambda: "restored 1" in log())
        second = start()
        until("the second start to end", lambda: second.poll() is not None)
        assert second.returncode == 0 and first.poll() is None, (second.returncode, first.poll())
        assert log().count("restored 1") == 1, "the second one read the list"
        assert "comes forward" in log()
        os.mkdir(t.path("other"))
        with open(t.path("other/settings.json"), "w", encoding="utf-8") as f:
            json.dump(t.read("settings.json"), f)
        other = start(t.path("other"))  # another folder is another list
        until("the other one's window", lambda: os.path.exists(t.path("other/YT Downloader.log"))
              and "first-run" in open(t.path("other/YT Downloader.log"), encoding="utf-8").read())
        assert other.poll() is None
        for p in (first, other):  # as in a crash
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        third = start()
        until("a start after a crash", lambda: log().count("restored 1") == 2)
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(third.pid)], capture_output=True)
        third.wait(10)
        closing = app.OneWindow(t.data)  # a window that is just closing: it owns the list, but doesn't answer
        assert closing.mine()
        fourth = start()
        time.sleep(4)
        assert fourth.poll() is None and log().count("restored 1") == 2, "didn't wait for the one that closes"
        closing.let_go()
        until("a start right after an update", lambda: log().count("restored 1") == 3)
        assert not runner.app_errors(t.path("other")), runner.app_errors(t.path("other"))
    finally:
        for p in started:
            if p.poll() is None:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)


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
    # Like the real helper: the download's own code is in the file's name.
    code = ("import json, sys, time; tag = json.load(open(sys.argv[-1]))['opts']['tag']; "
            f"f = {t.path('V [x ')!r} + tag + '].mp4'; open(f + '.part', 'w').close(); "
            "print(json.dumps(dict(status='downloading', progress=0.3, detail='x', file=f)), flush=True); time.sleep(60)")
    t.engine.child_cmd = lambda: [sys.executable, "-c", code]
    t.start()
    row = t.add("V")
    t.wait("the download", lambda: row.status == "downloading")
    assert os.path.exists(t.path(f"V [x {row.job.opts.tag}].mp4.part")) and row.job.opts.tag
    t.write("helper.json", procs.tree(next(iter(t.a.active.values())).proc.pid))
    t.a._cancel_row(row)
    t.quit()


def stayed_cancelled(t):
    import procs
    left = procs.still_running({int(p): exe for p, exe in t.read("helper.json").items()}, 0)
    t.engine.JobProcess = Held
    t.start()
    assert t.rows() == {"V": "cancelled"}, f"a cancelled download came back: {t.rows()}"
    files = [f for f in os.listdir(t.path("")) if f.startswith("V [x")]
    assert not left and not files, (left, files)


CHECKS["quit_right_after_cancel"] += (stayed_cancelled,)


# --------------------------------------------------------------------------- #
# Nothing of the user's gets lost
# --------------------------------------------------------------------------- #
@check
def settings_on_a_full_disk(t):
    """The disk is full while the settings are saved: the ones from before stay, all of them."""
    import builtins
    a = t.start()
    a.date_var.set(True)
    a.ck_var.set("firefox")
    a._persist()
    before = t.read("settings.json")
    assert before["date_in_name"] is True and before["cookies"] == "firefox", before
    full = []

    class Full:
        """A file of which the first 30 characters still fit."""
        def __init__(self, f):
            self.f, self.room = f, 30

        def write(self, text):
            self.f.write(text[:self.room])
            self.f.flush()
            self.room -= len(text)
            if self.room < 0:
                full.append(self.f.name)
                raise OSError(28, "No space left on device")

        def __getattr__(self, name):
            return getattr(self.f, name)

        def __enter__(self):
            return self

        def __exit__(self, *e):
            self.f.close()

    def opened(path, mode="r", *more, **k):
        f = builtins.open(path, mode, *more, **k)
        return Full(f) if "w" in mode and "settings" in os.path.basename(str(path)) else f
    t.app.open = opened
    a.date_var.set(False)
    a._persist()
    del t.app.open
    assert full, "the full disk was never met"
    assert t.read("settings.json") == before == {"version": before["version"], **t.app.load_settings()}
    a._persist()  # there is room again
    assert t.read("settings.json") == {**before, "date_in_name": False}


@check
def list_survives_a_crash(t):
    """Added to the queue, and a few seconds later the app is gone without a word: it is in the list next time."""
    t.engine.JobProcess = Held
    t.start()
    began = time.monotonic()
    t.add("Straße مقابلة 🎬")
    t.wait("the list to be saved by itself", lambda: os.path.exists(t.path("queue.json"))
           and [r["title"] for r in t.read("queue.json")["rows"]] == ["Straße مقابلة 🎬"], 6)
    assert time.monotonic() - began < 15, "it took too long to be saved"
    # this process now ends without Quit, as in a crash


def still_in_the_list(t):
    t.engine.JobProcess = Held
    t.start()
    assert list(t.rows()) == ["Straße مقابلة 🎬"], t.rows()
    t.wait("it to go on by itself", lambda: Held.runs)


CHECKS["list_survives_a_crash"] += (still_in_the_list,)

CHOSEN = {"mode": "Audio", "quality": "720p", "codec": "Highest quality · VP9/AV1", "audio_format": "wav",
          "audio_bitrate": "128", "subtitles": True, "sub_langs": ["fr", "ja"], "cookies": "firefox",
          "date_in_name": True}  # and out_dir; each another value than a fresh install has


@check
def every_setting_stays(t):
    """Every setting is changed, the app closed and opened again: each is as it was left."""
    a = t.start()
    a._persist()
    fresh = t.read("settings.json")
    changed = {**CHOSEN, "out_dir": t.path("Meine Videos مقابلة")}
    known = set(t.app.SETTING_TYPES) - {"playlist", "tour_seen", "last_version_seen"}  # playlists are switched off
    assert set(changed) == known == {k for k in known if fresh[k] != changed[k]}, (known ^ set(changed), fresh)
    a.dir_var.set(changed["out_dir"])
    t.choose(a.res_field, "720p")
    t.choose(a.fmt_field, t.app.CODEC_NAMES[changed["codec"]])
    for code in changed["sub_langs"]:
        t.choose(a.sub_field, t.engine.SUB_LANGS[code])
        t.app.close_popup()
    a._set_mode(changed["mode"])
    t.choose(a.fmt_field, "128 kbps")
    t.choose(a.res_field, "WAV")
    a.ck_var.set(changed["cookies"])
    a.date_var.set(changed["date_in_name"])
    t.quit()


def every_setting_stayed(t):
    a = t.start()
    changed = {**CHOSEN, "out_dir": t.path("Meine Videos مقابلة")}
    saved = t.read("settings.json")
    assert {k: saved.get(k) for k in changed} == changed, saved
    o = a._collect_options()
    now = {k: getattr(o, k) for k in changed}
    assert now == {**changed, "mode": "audio"}, now
    assert a.res_field.get() == "WAV" and a.sub_lang_vars["ja"].get() and not a.sub_lang_vars["en"].get(), a.res_field.get()


CHECKS["every_setting_stays"] += (every_setting_stayed,)


# --------------------------------------------------------------------------- #
# The app used as a person does: the real lookup and download, from a small website on this PC
# --------------------------------------------------------------------------- #
@check
def used_by_a_person(t):
    """Paste a link, pick a smaller version, Add to queue, Pause, Resume, open the file; then the window's X while
    something downloads, Enter at the question, and the X again when all is done. Only buttons and events."""
    import website
    title = "Straße مقابلة 🎬"
    ff = t.engine.find_ffmpeg()
    site = website.Website(t.path("site"), ff)
    first, other = site.add(title, 8), site.add("Other video", 5)
    out = t.path("Videos")
    os.mkdir(out)
    t.write("settings.json", {"version": 1, "tour_seen": True, "last_version_seen": "999.0.0", "out_dir": out})
    a = t.start()
    copied, shown = [""], []
    a.clipboard_get = lambda: copied[0]  # never the real clipboard
    t.app.reveal = shown.append  # never a real Explorer window

    def every(w):
        yield w
        for c in w.winfo_children():
            yield from every(c)
    paste_btn = next(w for w in every(a) if isinstance(w, t.app.ctk.CTkButton) and w.cget("text") == "Paste")

    def paste(link, its_title):
        t.doing(f"looking up {its_title}")
        copied[0] = link
        t.press(paste_btn)
        t.wait("the lookup", lambda: a.info_url == link or a.retry_btn.winfo_ismapped(), 60)
        assert a.info_url == link and a.title_var.get() == its_title, \
            f"the lookup of a good link: {a.p_state.cget('text')!r}, title {a.title_var.get()!r}"

    def one_row(n):
        assert len(a.rows) == n, f"{len(a.rows)} downloads in the list after {n} presses; it says {a.p_state.cget('text')!r}"
        return max(a.rows.values(), key=lambda r: r.job.id)

    def halfway(row, name):
        """Its first two pieces (and the start of the file, which makes three) are on the disk, the next don't come."""
        def reached():
            notes = [f for f in os.listdir(out) if f.endswith(".ytdl")]
            return row.status == "downloading" and site.waiting and {f"{name}-00001.m4s", f"{name}-00002.m4s"} <= set(
                site.sent) and notes and '"index": 3' in open(os.path.join(out, notes[0]), encoding="utf-8").read()
        t.wait("the download to be halfway", reached, 60)

    def finished(row, height, seconds, name):
        site.go_on()
        t.wait("the download to end", lambda: row.status in ("done", "error"), 60)
        assert row.status == "done", row.detail_text
        assert os.path.dirname(row.filepath) == out and os.path.basename(row.filepath) == name, row.filepath
        got = website.what_is_in(row.filepath, ff)
        assert got["height"] == height and abs(got["picture"] - seconds) < 0.5 and abs(got["sound"] - seconds) < 0.5, \
            f"chosen: {height}p, {seconds} s with sound; in the file: {got}"

    paste(first, title)
    assert a.res_field.get() == "360p", a.res_field.get()
    t.doing("picking 180p")
    t.choose(a.res_field, "180p")
    assert a.res_field.get() == "180p", a.res_field.get()

    t.doing("adding it to the queue")
    site.hold(2)
    t.press(a.dl_btn)
    row = one_row(1)
    halfway(row, f"{title}/180")
    t.doing("pausing it")
    t.press(row.act)
    t.wait("the pause", lambda: row.status == "paused")
    site.go_on()
    asked = len(site.asked)
    t.settle(1)
    assert row.status == "paused" and len(site.asked) == asked, "it went on although it was paused"
    paste(other, "Other video")
    t.doing("resuming it with another link in the box")
    t.press(row.act)
    t.wait("it to go on", lambda: row.status != "paused", 5)
    finished(row, 180, 8, f"{title} - 180p.mp4")
    assert row.job.url == first and os.listdir(out) == [f"{title} - 180p.mp4"], (row.job.url, os.listdir(out))
    again = [n for n in (1, 2) if site.asked.count(f"{title}/180-0000{n}.m4s") != 1]
    assert not again, f"Resume fetched pieces again that were there: {again}"
    assert not [x for x in site.asked if not x.startswith((f"{title}/180-", f"{title}/sound-"))], site.asked
    t.press(row.act)
    assert shown == [row.filepath], shown

    t.doing("closing the window while something downloads")
    site.hold(2)
    t.press(a.dl_btn)
    second = one_row(2)
    halfway(second, "Other video/360")
    press_x(a)
    try:
        t.wait("the question", a._asking, 5)
    except tkinter.TclError:
        raise AssertionError("the X closed the window at once, without a question") from None
    t.settle(0.3)
    assert second.status == "downloading" and second.job.id in a.active, t.rows()
    t.doing("pressing Enter at the question")
    dialog = a._quit_dialog
    t.wait("the keyboard to be with the question", lambda: str(dialog.focus_get() or "").startswith(str(dialog)), 5)
    dialog.focus_get().event_generate("<Return>")
    t.wait("the question to go", lambda: not a._asking(), 5)
    t.settle(0.5)
    assert second.status == "downloading" and not a._closing, f"Enter stopped the download: {t.rows()}"
    finished(second, 360, 5, "Other video - 360p.mp4")
    t.doing("closing the window with nothing running")

    def close():
        press_x(a)
        t.settle(8)
    t.quit(lambda: len(os.listdir(out)) == 2, close)


def press_x(win):
    """What Windows sends when the X of a window is pressed."""
    import ctypes
    ctypes.windll.user32.PostMessageW(ctypes.c_void_p(int(win.wm_frame(), 16)), 0x10, 0, 0)  # WM_CLOSE


used_by_a_person.limit = 300


def both_in_the_list(t):
    t.engine.JobProcess = Held
    t.start()
    assert t.rows() == {"Straße مقابلة 🎬": "done", "Other video": "done"}, t.rows()
    for title, name in (("Straße مقابلة 🎬", "Straße مقابلة 🎬 - 180p.mp4"), ("Other video", "Other video - 360p.mp4")):
        assert t.row(title).filepath == t.path(os.path.join("Videos", name)) and os.path.isfile(t.row(title).filepath)
    t.settle(1)
    assert not Held.runs, "a finished one was started again"


CHECKS["used_by_a_person"] += (both_in_the_list,)


# --------------------------------------------------------------------------- #
# Outside: one process per step
# --------------------------------------------------------------------------- #
def inside(name, step, root) -> None:
    sys.path.insert(0, root)
    leave = os._exit  # a check can put a stand-in there
    code = 1
    try:
        on, before = runner.desktop(), threading.enumerate()
        if not on or on != os.environ.get("YTDL_TEST_DESKTOP"):
            raise RuntimeError(f"this would open windows on the desktop {on!r}")
        t = T(os.environ["YTDL_TEST_DATA_DIR"])
        threading.excepthook = lambda e: t.tell("thread", "".join(  # until the app puts its own there
            traceback.format_exception(e.exc_type, e.exc_value, e.exc_traceback)))
        left = CHECKS[name][step](t)
        assert left is None, f"a step must do its work and return nothing, not {left!r}"
        t.over(before)
        code = 0
    except Exception:  # noqa: BLE001
        traceback.print_exc()
    sys.stdout.flush()
    sys.stderr.flush()
    leave(code)


def verdict(code, out, told, errors) -> str:
    """Why this step failed, or "". `told`: what the step reported; `errors`: what the app wrote into its log."""
    def words(kind):
        return [x[1] for x in told if x[0] == kind]
    where = f" (while {words('doing')[-1]})" if words("doing") else ""
    if words("wrong"):
        return words("wrong")[-1] + where
    if code:
        return out.strip() + where or f"ended with code {code}{where}"
    if ["over"] not in told:
        return f"{out.strip()}\nthe app or the check ended this process before the check was over{where}".strip()
    bad = runner.wrong_errors(words("thread") + errors, [x[1:] for x in told if x[0] == "expect"])
    if bad:
        return "\n".join(bad).strip() + "\nan error the app only wrote into its log: " + bad[0].strip().splitlines()[-1]
    return ""


def run_step(name, step, root, data, limit, before) -> tuple:
    """(why it failed or "", all errors the app's log holds by now). `before`: those it held before this step."""
    fd, report = tempfile.mkstemp(prefix="ytdl_told_")  # not in the app's folder: some checks look at all that is there
    os.close(fd)
    temp, late = os.path.join(data, "temp"), ""
    try:
        proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--inside", name, str(step), root],
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8",
                                errors="replace", creationflags=0x08000000,
                                env={**os.environ, **runner.offline(), "YTDL_TEST_DATA_DIR": data, "TEMP": temp, "TMP": temp,
                                     # Nobody sees this desktop: windows may come forward and take the keyboard.
                                     "YTDL_TEST_BEHIND": "", "PYTHONIOENCODING": "utf-8", "YTDL_TEST_REPORT": report})
        group = runner.Together(proc._handle)
        try:
            out = proc.communicate(timeout=limit)[0]
        except subprocess.TimeoutExpired:
            late = f"\n{'still running' if proc.poll() is None else 'something it started is still running'} after {limit:g} s"
            group.close()
            out = proc.communicate(timeout=30)[0]
        finally:
            group.close()
        with open(report, encoding="utf-8") as f:
            told = [json.loads(x) for x in f if x.endswith("\n")]
    finally:
        os.remove(report)
    errors = runner.app_errors(data)
    if ["started"] in told and not any(os.path.isfile(os.path.join(x, "YT Downloader.log")) for x in (data, temp)) \
            or errors[:len(before)] != before:
        return f"{out}\nthe app's log is gone or was replaced, so nobody knows what went wrong", errors
    return verdict(proc.returncode or bool(late), out + late, told, errors[len(before):]), errors


def main(argv) -> int:
    o = runner.options(argv, values=("--only", "--app", "--limit"))
    root, limit = os.path.abspath(o.get("--app", ROOT)), runner.seconds(o.get("--limit"), 0)
    if not os.path.isfile(os.path.join(root, "app.py")):
        runner.refuse(f"There is no app.py in {root}.")
    with open(os.path.join(root, "app.py"), encoding="utf-8") as f:
        if "YTDL_TEST_DATA_DIR" not in f.read():
            runner.refuse(f"The app in {root} is too old for these checks: it would use its real settings and list.")
    names = runner.pick(o.get("--only"), CHECKS)
    if not os.environ.get("YTDL_TEST_DESKTOP"):
        runner.end_together()
        return runner.on_hidden_desktop([os.path.abspath(__file__), *argv])
    passed = 0
    for name in names:
        data = tempfile.mkdtemp(prefix="ytdl_app_")
        os.mkdir(os.path.join(data, "temp"))  # never the real one: the app removes its old installers there
        why, errors, ran = "", [], 0
        try:
            for step, fn in enumerate(CHECKS[name]):
                why, errors = run_step(name, step, root, data, limit or getattr(fn, "limit", LIMIT), errors)
                ran += 1
                if why:
                    break
        finally:
            shutil.rmtree(data, ignore_errors=True)
        if not why and ran != len(CHECKS[name]) or not ran:
            why = f"only {ran} of its {len(CHECKS[name])} steps ran"
        passed += not why
        print(f"FAIL  {name}: {why.splitlines()[-1]}\n{why}" if why else f"PASS  {name}", flush=True)
    print(f"\n{passed} passed, {len(names) - passed} failed")
    return 0 if names and passed == len(names) else 1


runner.extra(globals())
if __name__ == "__main__":
    if sys.argv[1:2] == ["--inside"]:
        inside(sys.argv[2], int(sys.argv[3]), sys.argv[4])
    sys.exit(main(sys.argv[1:]))
