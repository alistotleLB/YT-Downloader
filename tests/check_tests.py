"""Do the test programs notice when a check doesn't do its work? They get checks that are wrong on purpose.

    .venv\\Scripts\\python.exe tests\\check_tests.py                  all of it (about two minutes)
    .venv\\Scripts\\python.exe tests\\check_tests.py --only engine,app  one or more of: options, engine, app, visual

Run it after changing tests\\runner.py or the running part of check_engine.py, check_app.py or visual.py.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import runner  # noqa: E402

# name -> (the check's code, whether it must pass, what has to be said about it)
ENGINE = {
    "zz_ok": ("pass", True, ""),
    "zz_fails": ("assert 1 == 2, 'on purpose'", False, "on purpose"),
    "zz_exits_0": ("sys.exit(0)", False, "before the check was over (code 0)"),
    "zz_dies": ("os._exit(0)", False, "before the check was over (code 0)"),
    "zz_thread_error": ("t = threading.Thread(target=lambda: 1 / 0); t.start(); t.join()", False, "ZeroDivisionError"),
    "zz_hangs": ("time.sleep(600)", False, "still running after"),
    "zz_late_thread": ("threading.Timer(1, lambda: 1 / 0).start()", False, "ZeroDivisionError"),
    "zz_late_thread_of_a_thread": ("threading.Timer(0.5, lambda: threading.Timer(0.5, lambda: 1 / 0).start()).start()", False,
                                   "ZeroDivisionError"),
    "zz_never_awaited": ("yield; assert 1 == 2", False, "return nothing"),
    "zz_after_it": ("pass", True, ""),
    "zz_ends_badly": ("atexit.register(os._exit, 5)", False, "ended the test program right after it"),
}
APP = {
    "zz_ok": ("t.start()", True, ""),
    "zz_fails": ("assert 1 == 2, 'on purpose'", False, "on purpose"),
    "zz_exits_0": ("sys.exit(0)", False, "before the check was over"),
    "zz_dies": ("os._exit(0)", False, "before the check was over"),
    "zz_app_quits_early": ("a = t.start(); a._quit_now(); assert 1 == 2", False, "before the check was over"),
    "zz_closes_later": ("a = t.start(); a.after(300, a._quit_now); t.settle(3)", False, "before the check was over"),
    "zz_quits_as_asked": ("t.start(); t.quit()", True, ""),
    "zz_quits_but_wrong": ("t.start(); t.quit(lambda: 1 == 2)", False, "not as it should have been"),
    "zz_something_else_ends_it": ("t.start(); t.quit(how=lambda: os._exit(0))", False, "not as it should have been"),
    "zz_quits_too_early": ("a = t.start(); a._persist = lambda: os._exit(0); t.quit()", False, "not as it should have been"),
    "zz_does_not_quit": ("a = t.start(); a._quit_now = lambda: None; t.quit()", False, "still open"),
    "zz_button_error": ("a = t.start(); a.dl_btn.configure(command=lambda: 1 / 0); a.dl_btn.invoke()", False,
                        "ZeroDivisionError"),
    "zz_press_error": ("a = t.start(); a.dl_btn.configure(command=lambda: 1 / 0); t.press(a.dl_btn)", False,
                       "ZeroDivisionError"),
    "zz_timer_error": ("a = t.start(); a.after(10, lambda: 1 / 0); t.settle(1)", False, "ZeroDivisionError"),
    "zz_error_then_quit": ("a = t.start(); a.after(10, lambda: 1 / 0); t.settle(1); t.quit()", False, "ZeroDivisionError"),
    "zz_thread_error": ("t.start(); x = threading.Thread(target=lambda: 1 / 0); x.start(); x.join()", False,
                        "ZeroDivisionError"),
    "zz_thread_before_app": ("x = threading.Thread(target=lambda: 1 / 0); x.start(); x.join()", False, "ZeroDivisionError"),
    "zz_expected_error": ("a = t.start(); t.expect('ZeroDivisionError'); a.after(10, lambda: 1 / 0); t.settle(1)", True, ""),
    "zz_expected_but_none": ("t.start(); t.expect('ZeroDivisionError')", False, "1 times too seldom"),
    "zz_expected_once": ("a = t.start(); t.expect('ZeroDivisionError'); [a.after(10, lambda: 1 / 0) for _ in '12']; t.settle(1)",
                         False, "1 times too often"),
    "zz_expected_twice": ("a = t.start(); t.expect('ZeroDivisionError'); t.expect('ZeroDivisionError'); a.after(10, lambda: 1 / 0); "
                          "t.settle(1)", False, "1 times too seldom"),
    "zz_late_thread": ("t.start(); threading.Timer(1, lambda: 1 / 0).start()", False, "ZeroDivisionError"),
    "zz_never_awaited": ("yield; assert 1 == 2", False, "return nothing"),
    "zz_holds_output": ("subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(600)'], stdout=sys.stdout, creationflags=0x08000000)", False,
                        "something it started"),
    "zz_covered": ("a = t.start(); a.update(); import tkinter as tk; tk.Frame(a).place(relwidth=1, relheight=1); t.press(a.dl_btn)",
                   False, " hits "),
    "zz_hangs": ("time.sleep(600)", False, "still running after"),
}
APP_PATCH = "if sys.argv[1:2] == ['--inside']:\n    sys.path.insert(0, ROOT); "  # never in the process that watches
# name -> (what is changed in the program or the app, its arguments, what has to be said)
VISUAL = {
    "closes at the start": (APP_PATCH + "import app\n    app.App._build = lambda self: os._exit(0)",
                            ["--only", "01"], "no report"),
    "a picture of one colour": ("def grab(win, path):\n    from PIL import Image\n    Image.new('RGB', (900, 600), '#101214').save(path)",
                                ["--only", "01"], "one single colour"),
    "only a frame around one colour": (
        "def grab(win, path):\n    from PIL import Image\n    im = Image.new('RGB', (900, 600), '#ffffff')\n"
        "    im.paste('#101214', (1, 31, 899, 599)); im.save(path)", ["--only", "01"], "one single colour"),
    "no picture is saved": ("def grab(win, path):\n    pass", ["--only", "01"], "no picture"),
    "a timer breaks": (APP_PATCH + "import app\n    real = app.App._first_run\n"
                       "    app.App._first_run = lambda self: (self.after(50, lambda: 1 / 0), real(self))", ["--only", "01"],
                       "ZeroDivisionError"),
    "a thread breaks": (APP_PATCH + "import app\n    real = app.App._first_run\n"
                        "    app.App._first_run = lambda self: (threading.Thread(target=lambda: 1 / 0).start(), real(self))",
                        ["--only", "01"], "ZeroDivisionError"),
    "closing it breaks": (APP_PATCH + "import app\n    app.App.destroy = lambda self: 1 / 0", ["--only", "01"], "ZeroDivisionError"),
    "the app writes no log": (APP_PATCH + "import app\n    for h in list(app.LOG.handlers):\n        h.close(); app.LOG.removeHandler(h)\n"
                              "    os.remove(os.path.join(os.environ['YTDL_TEST_DATA_DIR'], 'YT Downloader.log'))", ["--only", "01"],
                              "wrote no log"),
    "a screen is left out": ("SHOTS = (*SHOTS, '99-never-made')", ["--only", "01,99"], "99-never-made"),
}
REFUSED = [(program, *args) for program in ("check_engine.py", "check_app.py", "visual.py", "check_tests.py")
           for args in (["--onyl", "names"], ["--only"], ["--only", "nonsense"], ["--only="], ["names"], ["--only", ""],
                        ["--only", "--limit"])] + [
    ("check_engine.py", "--only", "names,nonsense"), ("check_engine.py", "--only", "names,"),
    ("check_engine.py", "--only", "names", "--only", "options"), ("check_engine.py", "--limit", "soon"),
    ("check_app.py", "--only", "info_is_kept,own_code"), ("check_app.py", "--app", "Q:\\nowhere"),
    ("visual.py", "--only", "01,999"), ("visual.py", "--exe", "--only", "01"), ("visual.py", "--screens", "--only", "01"),
    ("visual.py", "--screen", "1x1@100"), ("visual.py", "--inside", "x"), ("check_engine.py", "--limit", "9" * 400)]


def run(program, *args, code=None) -> tuple:
    env = dict(os.environ, PYTHONIOENCODING="utf-8")
    env.pop("YTDL_TEST_EXTRA", None)
    with tempfile.TemporaryDirectory(prefix="ytdl_trial_") as d:
        if code is not None:
            env["YTDL_TEST_EXTRA"] = os.path.join(d, "extra.py")
            with open(env["YTDL_TEST_EXTRA"], "w", encoding="utf-8") as f:
                f.write(code)
        p = subprocess.run([sys.executable, os.path.join(HERE, program), *args], capture_output=True, env=env,
                           text=True, encoding="utf-8", errors="replace", timeout=900, creationflags=0x08000000)
    return p.returncode, p.stdout + p.stderr


def refused() -> list:
    wrong = []
    for program, *args in REFUSED:
        code, out = run(program, *args)
        if code != 2 or "Nothing was run" not in out:
            wrong.append(f"{program} {' '.join(args)}: code {code}, {out[-300:]!r}")
    return wrong


def trials(program, checks, head, *args) -> list:
    """All of them in one run, in this order: the ones after a check that breaks the program must still run."""
    code = "\n".join(f"@check\ndef {n}({head}):\n    {body}\n" for n, (body, *_) in checks.items())
    end, out = run(program, "--only", ",".join(checks), *args, code=code)
    good = sum(ok for _, ok, _ in checks.values())
    wrong = []
    for n, (_, ok, said) in checks.items():
        lines = re.findall(rf"^(PASS|FAIL)  {n}\b(.*(?:\n(?!PASS|FAIL).*)*)", out, re.M)
        if not lines or any(x[0] != "PASS" for x in lines) == ok or said not in "".join(x[1] for x in lines):
            wrong.append(f"{program} {n}: should {'pass' if ok else 'fail'}, said {lines}")
    if end != 1 or f"\n{good} passed, {len(checks) - good} failed" not in out:
        wrong.append(f"{program}: code {end}, should count {good} passed: {out[-400:]!r}")
    end, out = run(program, "--only", "zz_ok", code=code)
    if end or "1 passed, 0 failed" not in out:
        wrong.append(f"{program}: a good check alone ends with code {end}: {out[-400:]!r}")
    return wrong


def pictures() -> list:
    wrong = []
    for what, (code, args, said) in VISUAL.items():
        end, out = run("visual.py", "--quiet", *args, code=code)
        if end != 1 or said not in out:
            wrong.append(f"visual.py, {what}: code {end}, {out[-500:]!r}")
    end, out = run("visual.py", "--quiet", "--only", "01", code="")
    if end or "01-empty" not in out:
        wrong.append(f"visual.py, unchanged: code {end}, {out[-500:]!r}")
    return wrong


def engine() -> list:
    wrong = trials("check_engine.py", ENGINE, "", "--limit", "15")
    # What is registered this way runs when the whole program ends, so it can't be one of the trials above.
    end, out = run("check_engine.py", "--only", "zz_last", code="@check\ndef zz_last():\n    atexit.register(lambda: 1 / 0)\n")
    if end != 1 or "FAIL  zz_last: ended the test program right after it" not in out:
        wrong.append(f"check_engine.py, an error while Python ends: code {end}, {out[-400:]!r}")
    return wrong


GROUPS = {"options": refused, "engine": engine,
          "app": lambda: trials("check_app.py", APP, "t", "--limit", "30"), "visual": pictures}


def main(argv) -> int:
    runner.end_together()
    names, bad = runner.pick(runner.options(argv, values=("--only",)).get("--only"), GROUPS), 0
    for n in names:
        wrong = GROUPS[n]()
        bad += bool(wrong)
        print(f"{'FAIL' if wrong else 'PASS'}  {n}" + "".join(f"\n    {w}" for w in wrong), flush=True)
    print(f"\n{len(names) - bad} passed, {bad} failed")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
