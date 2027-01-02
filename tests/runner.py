"""What the test programs share: strict options, and the errors the app only wrote into its log.

A test program must never say "passed" about something it didn't run or didn't look at:
- options() refuses every word it doesn't know, and pick() every name.
- app_errors() finds what went wrong behind a button or a timer: the app logs such an error and goes on.
- on_hidden_desktop() runs a program on a Windows desktop of its own that nobody sees. Tk asks Windows for the
  foreground each time it shows a window (wm deiconify). Windows mostly refuses, but not always, so a test window that
  only opens behind the others can still come forward.
- YTDL_TEST_EXTRA=<file> adds that Python file to a test program. tests/check_tests.py uses it to put in checks that
  are wrong on purpose.
"""
from __future__ import annotations

import os
import re
import sys


def refuse(why: str):
    print(why + "\nNothing was run.", flush=True)
    sys.exit(2)


def options(argv, flags=(), values=()) -> dict:
    """{"--only": "a,b", "--live": True}. Anything unknown, doubled or without its value ends the program with 2."""
    found, todo = {}, list(argv)
    while todo:
        word = todo.pop(0)
        if word not in (*flags, *values):
            refuse(f"Unknown option: {word} (known: {', '.join((*flags, *values))})")
        if word in found:
            refuse(f"{word} was given twice.")
        if word in values and (not todo or not todo[0].strip() or todo[0].startswith("--")):
            refuse(f"{word} needs a value after it.")
        found[word] = todo.pop(0) if word in values else True
    return found


def pick(only, known) -> list:
    """The names of --only a,b (None: all of them). One unknown name refuses the whole list."""
    if only is None:
        return list(known)
    names = list(dict.fromkeys(x.strip() for x in only.split(",")))
    unknown = [n or "(an empty name)" for n in names if n not in known]
    if unknown:
        refuse("No such name: " + ", ".join(unknown))
    return names


for _out in (sys.stdout, sys.stderr):  # a title with an emoji must not end the run where the output can't show it
    if hasattr(_out, "reconfigure"):
        _out.reconfigure(errors="backslashreplace")
if sys.flags.optimize:  # PYTHONOPTIMIZE or -O: Python then leaves out every assert, and each check would pass
    refuse("The checks need Python's assert statements: start them without -O and PYTHONOPTIMIZE.")


def seconds(text, usual: float) -> float:
    """--limit: how long one check may take, for a PC that is very busy."""
    if text is None:
        return usual
    if not re.fullmatch(r"\d{1,6}(\.\d+)?", text) or not float(text):
        refuse(f"--limit needs a number of seconds, not {text}.")
    return float(text)


def app_errors(data: str) -> list:
    """Every error in the app's log in this data folder, oldest first, each with the lines that belong to it."""
    found, mine = [], False
    names = ("YT Downloader.log.1", "YT Downloader.log")
    for name in (*names, *(os.path.join("temp", n) for n in names)):
        try:
            with open(os.path.join(data, name), encoding="utf-8", errors="replace") as f:
                lines = f.read().splitlines()
        except FileNotFoundError:
            continue
        for line in lines:
            m = re.match(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d,\d+  (\w+) +(.*)", line)
            if m:
                mine = m.group(1) in ("ERROR", "CRITICAL")
                if mine:
                    found.append(m.group(2))
            elif mine:
                found[-1] += "\n" + line
    return found


def wrong_errors(errors: list, expected: list) -> list:
    """Errors nobody expected, and expected ones that came too seldom or too often. `expected`: [(words, how often)].
    Only the error's own first and last line count, not the source lines in between."""
    wrong, left = [], {}
    for words, times in expected:
        left[words] = left.get(words, 0) + times
    for e in errors:
        lines = e.strip().splitlines() or [""]
        words = next((w for w in left if w in lines[0] or w in lines[-1]), None)
        if words is None:
            wrong.append(e)
        else:
            left[words] -= 1
    return wrong + [f"the expected error {w!r} came {abs(n)} times {'too often' if n < 0 else 'too seldom'}" for w, n in left.items() if n]


def offline() -> dict:
    """For the environment of what must stay on this PC: every other address goes to a proxy that isn't there, and a
    proxy of this PC's own can't get in between the app and our little websites."""
    nobody, here = "http://127.0.0.1:9", "127.0.0.1,localhost"
    return {**dict.fromkeys(("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"), nobody), "NO_PROXY": here}


class Together:
    """A Windows job object. What is in it, with everything that starts, ends when it is closed, and also when this
    process ends, however that comes."""

    def __init__(self, process=None):
        """`process`: a process handle; None: this process itself, so everything it starts from now on."""
        import ctypes
        import ctypes.wintypes as W

        class Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
            _fields_ = [("times", ctypes.c_int64 * 2), ("flags", W.DWORD), ("sets", ctypes.c_size_t * 2), ("processes", W.DWORD),
                        ("affinity", ctypes.c_size_t), ("classes", W.DWORD * 2), ("io", ctypes.c_uint64 * 6),
                        ("memory", ctypes.c_size_t * 4)]
        self._k = k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = k.GetCurrentProcess.restype = W.HANDLE
        k.CreateJobObjectW.argtypes = [ctypes.c_void_p, W.LPCWSTR]
        k.SetInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
        k.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
        k.TerminateJobObject.argtypes, k.CloseHandle.argtypes = [W.HANDLE, W.UINT], [W.HANDLE]
        self._job, limits = k.CreateJobObjectW(None, None), Limits(flags=0x2000)  # KILL_ON_JOB_CLOSE
        if not self._job or not k.SetInformationJobObject(self._job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not k.AssignProcessToJobObject(self._job, int(process) if process is not None else k.GetCurrentProcess()):
            error = ctypes.get_last_error()
            if process is None or k.WaitForSingleObject(W.HANDLE(int(process)), 0) != 0:  # (it may have ended already)
                raise ctypes.WinError(error)

    def close(self) -> None:
        if self._job:
            self._k.TerminateJobObject(self._job, 1)
            self._k.CloseHandle(self._job)
            self._job = None


_all: list = []


def end_together() -> None:
    """Whatever this program starts from now on ends with it."""
    if not _all:
        _all.append(Together())


def threads_done(before: list, within: float = 10.0) -> None:
    """Wait for the threads a check started, and those that these start. Not for the ones marked daemon: they serve, or
    wait for work, and have no end."""
    import threading
    import time
    end = time.monotonic() + within
    while todo := [t for t in threading.enumerate()
                   if t not in before and not t.daemon and t is not threading.current_thread()]:
        todo[0].join(max(0, end - time.monotonic()))
        assert not todo[0].is_alive(), f"a thread of this check is still running: {todo[0].name}"


def desktop() -> str:
    """The Windows desktop this thread's windows open on ("Default": the one people see)."""
    import ctypes
    u, k = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    u.GetThreadDesktop.restype = ctypes.c_void_p
    u.GetUserObjectInformationW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p]
    name = ctypes.create_unicode_buffer(256)
    ok = u.GetUserObjectInformationW(u.GetThreadDesktop(k.GetCurrentThreadId()), 2, name, ctypes.sizeof(name), None)
    return name.value if ok else ""


def on_hidden_desktop(argv) -> int:
    """Run this Python program on an invisible desktop, with the same output, and return its exit code. Everything it
    starts opens there too. It finds the desktop's name in YTDL_TEST_DESKTOP."""
    import ctypes
    import ctypes.wintypes as W
    import msvcrt
    import subprocess

    class SI(ctypes.Structure):
        _fields_ = [("cb", W.DWORD), ("r1", W.LPWSTR), ("desktop", W.LPWSTR), ("title", W.LPWSTR), ("size", W.DWORD * 7),
                    ("flags", W.DWORD), ("show", W.WORD), ("r2", W.WORD), ("r3", ctypes.c_void_p), ("std", W.HANDLE * 3)]

    class PI(ctypes.Structure):
        _fields_ = [("process", W.HANDLE), ("thread", W.HANDLE), ("pid", W.DWORD), ("tid", W.DWORD)]
    u, k = ctypes.WinDLL("user32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    u.CreateDesktopW.restype = W.HANDLE
    u.CloseDesktop.argtypes = k.CloseHandle.argtypes = [W.HANDLE]
    k.WaitForSingleObject.argtypes, k.GetExitCodeProcess.argtypes = [W.HANDLE, W.DWORD], [W.HANDLE, ctypes.POINTER(W.DWORD)]
    name = f"ytdl_test_{os.getpid()}"
    desk = u.CreateDesktopW(name, None, None, 0, 0x10000000, None)
    if not desk:
        print(f"FAIL  the hidden desktop could not be made (Windows error {ctypes.get_last_error()}). Nothing was run.", flush=True)
        return 1
    si, pi, code = SI(), PI(), W.DWORD(1)
    si.cb, si.desktop, si.flags = ctypes.sizeof(SI), name, 0x100  # STARTF_USESTDHANDLES
    sys.stdout.flush()
    nothing = open(os.devnull)
    for i, f in enumerate((nothing, sys.stdout, sys.stderr)):
        h = msvcrt.get_osfhandle(f.fileno())
        os.set_handle_inheritable(h, True)
        si.std[i] = h
    os.environ["YTDL_TEST_DESKTOP"] = name
    try:
        cmd = ctypes.create_unicode_buffer(subprocess.list2cmdline([sys.executable, *argv]))
        if not k.CreateProcessW(None, cmd, None, None, True, 0x08000000, None, None, ctypes.byref(si), ctypes.byref(pi)):
            print(f"FAIL  could not start on the hidden desktop (Windows error {ctypes.get_last_error()}). Nothing was run.", flush=True)
            return 1
        try:
            while k.WaitForSingleObject(pi.process, 200) == 0x102:  # still running; short waits, so Ctrl+C gets through
                pass
            k.GetExitCodeProcess(pi.process, ctypes.byref(code))
        finally:
            k.CloseHandle(pi.thread)
            k.CloseHandle(pi.process)
    finally:
        del os.environ["YTDL_TEST_DESKTOP"]
        u.CloseDesktop(desk)
        nothing.close()
    return code.value


def extra(into: dict) -> None:
    path = os.environ.get("YTDL_TEST_EXTRA")
    if path:
        with open(path, encoding="utf-8") as f:
            exec(compile(f.read(), path, "exec"), into)
