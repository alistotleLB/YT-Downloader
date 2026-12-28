"""Helper processes that can't outlive the app. Each one is put in a Windows "job object" of its own: everything it
starts (ffmpeg, deno) belongs to it too, all of it can be ended at once, and Windows ends it by itself when this
app is gone, even after a crash. Only what is started with start() is in one: never the update installer. No window
code."""
from __future__ import annotations

import logging
import subprocess
import sys
from typing import Optional

if sys.platform == "win32":
    import ctypes
    import ctypes.wintypes as W

    class _Basic(ctypes.Structure):  # JOBOBJECT_BASIC_LIMIT_INFORMATION
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64), ("flags", W.DWORD),
                    ("min_set", ctypes.c_size_t), ("max_set", ctypes.c_size_t), ("processes", W.DWORD),
                    ("affinity", ctypes.c_size_t), ("priority", W.DWORD), ("scheduling", W.DWORD)]

    class _Limits(ctypes.Structure):  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("basic", _Basic), ("io", ctypes.c_uint64 * 6), ("process_memory", ctypes.c_size_t),
                    ("job_memory", ctypes.c_size_t), ("peak_process", ctypes.c_size_t),
                    ("peak_job", ctypes.c_size_t)]

    class _Count(ctypes.Structure):  # JOBOBJECT_BASIC_ACCOUNTING_INFORMATION
        _fields_ = [("times", ctypes.c_int64 * 4), ("faults", W.DWORD), ("total", W.DWORD), ("active", W.DWORD),
                    ("terminated", W.DWORD)]

    # A WinDLL of our own: types set on ctypes.windll would change them for every other library.
    _k = ctypes.WinDLL("kernel32", use_last_error=True)
    _k.CreateJobObjectW.restype = W.HANDLE
    _k.CreateJobObjectW.argtypes = [ctypes.c_void_p, W.LPCWSTR]
    _k.SetInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
    _k.QueryInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD, ctypes.c_void_p]
    _k.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]
    _k.TerminateJobObject.argtypes = [W.HANDLE, W.UINT]
    _k.CloseHandle.argtypes = [W.HANDLE]
    _nt = ctypes.WinDLL("ntdll")
    _nt.NtResumeProcess.argtypes = [W.HANDLE]
    SUSPENDED = 0x4  # CREATE_SUSPENDED


class Group:
    """One job object. Closing it (also by the end of this process, however that comes) ends what is in it."""

    def __init__(self, proc: subprocess.Popen):
        """Raises OSError when Windows refuses; the process then just runs without one."""
        self._h = None
        h = _k.CreateJobObjectW(None, None)
        if not h:
            raise ctypes.WinError(ctypes.get_last_error())
        limits = _Limits()
        limits.basic.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        # (When the app itself runs in someone else's job, this one lies inside that one: fine since Windows 8.)
        if not _k.SetInformationJobObject(h, 9, ctypes.byref(limits), ctypes.sizeof(limits)) \
                or not _k.AssignProcessToJobObject(h, int(proc._handle)):
            e = ctypes.WinError(ctypes.get_last_error())
            _k.CloseHandle(h)
            raise e
        self._h = h

    def running(self) -> int:
        """How many processes are still in it."""
        c = _Count()
        if not _k.QueryInformationJobObject(self._h, 1, ctypes.byref(c), ctypes.sizeof(c), None):
            return 1  # can't be told: don't claim that they are gone
        return c.active

    def end(self) -> None:
        _k.TerminateJobObject(self._h, 1)

    def __del__(self, _close=_k.CloseHandle if sys.platform == "win32" else None):
        if self._h:
            _close(self._h)
            self._h = None


def start(cmd: list, grouped: bool = False, **kw) -> subprocess.Popen:
    """subprocess.Popen for a helper. It is put in its group before its first instruction, so nothing it starts can
    be outside. Its `group` is None when Windows refused one (then it is an ordinary process, and the log says so);
    with `grouped` that is an OSError, and it never ran.
    The group ends with the Popen object, so keep that for as long as the helper should run."""
    if sys.platform != "win32":
        proc = subprocess.Popen(cmd, **kw)
        proc.group = None  # type: ignore[attr-defined]
        return proc
    proc = subprocess.Popen(cmd, **{**kw, "creationflags": kw.get("creationflags", 0) | SUSPENDED})
    proc.group = None  # type: ignore[attr-defined]
    try:
        try:
            proc.group = Group(proc)  # type: ignore[attr-defined]
        except OSError as e:
            if grouped:
                raise
            logging.getLogger("ytdl").warning("helper %d has no job object (%s): after a crash it could go on", proc.pid, e)
        if _nt.NtResumeProcess(int(proc._handle)) < 0:
            raise OSError("Windows didn't let it start")
    except BaseException:  # never leave one behind that waits for ever
        proc.kill()
        proc.wait()
        raise
    return proc
