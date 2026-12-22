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
        self.paused = self.cleaned = False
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
        emit(status="paused" if self.paused else "done", detail="Paused" if self.paused else "Done")

    def stop(self, pause=False):
        self.paused = pause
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
                why = out.strip()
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
