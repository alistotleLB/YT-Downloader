"""Windows processes for the tests: what one process started, and whether those still run.

Never by name alone: other programs on this PC use ffmpeg too. Never by "parent process ID" alone either: Windows
gives old IDs to new processes, so a program whose real parent ended long ago can look like a child of ours
(2026-12-22: a check took Brave's crash handler for one). A child is only a child if it started after its parent.
"""
import ctypes
import ctypes.wintypes as W
import time

k = ctypes.WinDLL("kernel32", use_last_error=True)
k.CreateToolhelp32Snapshot.restype = W.HANDLE
k.CreateToolhelp32Snapshot.argtypes = [W.DWORD, W.DWORD]
k.OpenProcess.restype = W.HANDLE
k.OpenProcess.argtypes = [W.DWORD, W.BOOL, W.DWORD]
k.CloseHandle.argtypes = [W.HANDLE]
k.GetProcessTimes.argtypes = [W.HANDLE] + [ctypes.POINTER(W.FILETIME)] * 4


class _Entry(ctypes.Structure):
    _fields_ = [("size", W.DWORD), ("usage", W.DWORD), ("pid", W.DWORD), ("heap", ctypes.c_size_t),
                ("module", W.DWORD), ("threads", W.DWORD), ("parent", W.DWORD), ("pri", W.LONG),
                ("flags", W.DWORD), ("exe", W.WCHAR * 260)]


k.Process32FirstW.argtypes = k.Process32NextW.argtypes = [W.HANDLE, ctypes.POINTER(_Entry)]


def running() -> dict:
    """{pid: (parent pid, exe name)} of every process."""
    snap = k.CreateToolhelp32Snapshot(2, 0)
    e, out = _Entry(size=ctypes.sizeof(_Entry)), {}
    more = k.Process32FirstW(snap, ctypes.byref(e))
    while more:
        out[e.pid] = (e.parent, e.exe.lower())
        more = k.Process32NextW(snap, ctypes.byref(e))
    k.CloseHandle(snap)
    return out


def started(pid: int) -> int:
    """When it started (0: it has ended, or it isn't ours to ask)."""
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return 0
    made, ended, a, b = (W.FILETIME() for _ in range(4))
    ok = k.GetProcessTimes(h, ctypes.byref(made), ctypes.byref(ended), ctypes.byref(a), ctypes.byref(b))
    k.CloseHandle(h)
    if not ok or ended.dwLowDateTime or ended.dwHighDateTime:
        return 0
    return (made.dwHighDateTime << 32) | made.dwLowDateTime


def tree(pid: int) -> dict:
    """{pid: "exe name, start time"} of a process and everything it started."""
    now, t0 = running(), started(pid)
    if pid not in now or not t0:
        return {}
    found, todo = {pid: f"{now[pid][1]}, {t0}"}, [(pid, t0)]
    while todo:
        up, since = todo.pop()
        for p, (parent, exe) in now.items():
            if parent == up and p not in found:
                t = started(p)
                if t >= since:
                    found[p] = f"{exe}, {t}"
                    todo.append((p, t))
    return found


def still_running(procs: dict, within: float = 5.0) -> dict:
    """Those of a tree() that haven't ended after `within` seconds."""
    end = time.time() + within
    while True:
        left = {p: what for p, what in procs.items() if started(p) == int(what.rsplit(", ", 1)[1])}
        if not left or time.time() > end:
            return left
        time.sleep(0.1)
