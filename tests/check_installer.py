"""The installer, end to end, without ever interrupting whoever is using the PC or touching a real copy.

    .venv\\Scripts\\python.exe tests\\check_installer.py                 the quick checks, about 8 minutes
    .venv\\Scripts\\python.exe tests\\check_installer.py --only <name>   one of them
    .venv\\Scripts\\python.exe tests\\check_installer.py --real          the built app (build_exe.bat first)
                                             [--from <folder>]        a built app somewhere else
    ... --nsi <file>   another copy of the script, e.g. an older one, to prove that a check catches its fault
    ... --old-nsi <file>   the same, but only for the version that is installed first: an update from that one
(Both need the test's names in the copy: APP and REGKEY "YT Downloader Test", and no SRC of its own.)

Every run builds its own installers from installer\\YT Downloader.nsi, under the name "YT Downloader Test"
(/DTESTNAME): their own Installed apps entry, shortcuts and folder. So a real copy on this PC doesn't matter,
and the clean-up only knows the test's names and its temporary folder. The run looks at the real copy before
and after, and fails if anything about it changed.

The quick checks install a small stand-in: a tiny program (made with makensis too) that only starts properly
when all its own files are there. They stop updates in every possible place (a locked file, no room, killed while
unpacking, killed between any two renames) and check each time that the old version still starts or comes back.
--real walks through the pages like a person, with the real app: install, open, update while open, remove.
Screens go to dist\\visual\\installer-*.png.

Everything runs on a separate, invisible Windows desktop; the run fails if one of its windows ever becomes the
foreground window. Everything it starts has a temporary AppData and a temporary TEMP of its own and can't go
online, so the app never looks for a real update or touches a downloaded one.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as W
import hashlib
import json
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import winreg

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import procs  # noqa: E402
from visual import _PI, _SI, OUT, ROOT, grab, k, u  # noqa: E402

DESKTOP = "ytdl_installer_test"  # not the one of tests\visual.py: both can run at the same time
APP = "YT Downloader Test"       # everything the test's installers make carries this name
REAL = "YT Downloader"           # only ever read
EXE, UNINST = "YT Downloader.exe", "Uninstall YT Downloader.exe"  # the app looks for this name, so it stays
UNINSTALL_KEYS = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
REGKEY = UNINSTALL_KEYS + "\\" + APP
TMP_PREFIX = "ytdl_installer_"
WM_COMMAND, WM_CLOSE = 0x0111, 0x0010
NO_FILE = ctypes.c_void_p(-1).value  # INVALID_HANDLE_VALUE
MAKENSIS = next((p for p in (os.path.join(os.environ.get(v, ""), "NSIS", "makensis.exe")
                             for v in ("ProgramFiles(x86)", "ProgramFiles")) if os.path.isfile(p)), "")


def option(name: str, default=None):
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def shortcuts(name: str) -> list:
    out = []
    for csidl in (0x0002, 0x0010):  # the Start menu's Programs, the desktop (where the installer puts them)
        buf = ctypes.create_unicode_buffer(260)
        ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
        out.append(os.path.join(buf.value, f"{name}.lnk"))
    return out


def reg_values(key: str):
    """{name: value} of a key of this user, None when it isn't there."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as h:
            return {n: v for n, v, _ in (winreg.EnumValue(h, i) for i in range(winreg.QueryInfoKey(h)[1]))}
    except OSError:
        return None


def files_in(folder: str) -> dict:
    """{relative path: (size, time)} of everything in it."""
    out = {}
    for d, _, names in os.walk(folder):
        for n in names:
            s = os.stat(os.path.join(d, n))
            out[os.path.relpath(os.path.join(d, n), folder)] = (s.st_size, s.st_mtime_ns)
    return out


def content(folder: str) -> dict:
    """{relative path: fingerprint}."""
    out = {}
    for name in files_in(folder):
        with open(os.path.join(folder, name), "rb") as f:
            out[name] = hashlib.md5(f.read()).hexdigest()
    return out


def image_of(pid: int) -> str:
    h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    buf, size = ctypes.create_unicode_buffer(1024), W.DWORD(1024)
    ok = k.QueryFullProcessImageNameW(W.HANDLE(h), 0, buf, ctypes.byref(size))
    k.CloseHandle(W.HANDLE(h))
    return buf.value if ok else ""


def processes_in(place: str) -> list:
    """Running programs whose exe is this file, or lies in this folder."""
    place = os.path.normcase(os.path.abspath(place))
    out = []
    for pid in procs.running():
        exe = os.path.normcase(image_of(pid))
        if exe == place or exe.startswith(place + os.sep):
            out.append(pid)
    return out


# --------------------------------------------------------------------------- #
# Outside: hidden desktop + foreground watch (same as tests\visual.py)
# --------------------------------------------------------------------------- #
def real_copy() -> dict:
    """What a real installed copy looks like: the test may not change any of it."""
    links = {}
    for p in shortcuts(REAL):
        if os.path.isfile(p):
            with open(p, "rb") as f:
                links[p] = hashlib.md5(f.read()).hexdigest()
    temp = tempfile.gettempdir()  # a downloaded update waits here
    updates = {n: os.path.getsize(os.path.join(temp, n)) for n in os.listdir(temp) if n.startswith("YT-Downloader")}
    return {"downloaded update": updates, "files": files_in(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", REAL)),
            "entry": reg_values(UNINSTALL_KEYS + r"\YTDownloader"), "shortcuts": links}


def clean_up(tmp: str) -> None:
    """Only the test's own folder and the things that carry the test's own name."""
    assert os.path.basename(tmp).startswith(TMP_PREFIX) and APP != REAL
    for pid in processes_in(tmp):
        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
    for p in shortcuts(APP):
        if os.path.isfile(p):
            os.remove(p)
        elif os.path.isdir(p):  # from the check "no_shortcut"
            os.rmdir(p)
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REGKEY)
    except OSError:
        pass
    for _ in range(20):
        shutil.rmtree(tmp, ignore_errors=True)
        if not os.path.exists(tmp):
            return
        time.sleep(0.5)


def outside() -> int:
    if not MAKENSIS:
        print("NSIS (makensis.exe) was not found. Install it with:  winget install NSIS.NSIS")
        return 1
    if "--real" in sys.argv and not os.path.isfile(os.path.join(built_app(), EXE)):
        print(f"No built app in {built_app()}. Build first (build_exe.bat), or name one with --from.")
        return 1
    for name in os.listdir(tempfile.gettempdir()):  # what a stopped earlier run left
        m = re.match(re.escape(TMP_PREFIX) + r"(\d+)_", name)
        if m and int(m.group(1)) not in procs.running():
            clean_up(os.path.join(tempfile.gettempdir(), name))
    before = real_copy()
    os.makedirs(OUT, exist_ok=True)
    u.CreateDesktopW.restype = W.HANDLE
    hdesk = u.CreateDesktopW(DESKTOP, None, None, 0, 0x10000000, None)
    if not hdesk:
        print("Could not create the hidden desktop:", ctypes.GetLastError())
        return 1
    tmp = tempfile.mkdtemp(prefix=f"{TMP_PREFIX}{os.getpid()}_")
    appdata = os.path.join(tmp, "appdata")
    os.makedirs(appdata)
    temp = os.path.join(tmp, "temp")
    os.makedirs(temp)
    nowhere = "http://127.0.0.1:9"  # a proxy that isn't there: nothing gets online
    env = dict({a: b for a, b in os.environ.items() if a.upper() not in ("NO_PROXY", "ALL_PROXY")},
               APPDATA=appdata, TEMP=temp, TMP=temp, HTTP_PROXY=nowhere, HTTPS_PROXY=nowhere,
               YTDL_STANDIN=os.path.join(tmp, "started.txt"))
    block = "".join(f"{a}={b}\0" for a, b in env.items()) + "\0"
    si = _SI()
    si.cb = ctypes.sizeof(_SI)
    si.lpDesktop = DESKTOP
    pi = _PI()
    report = os.path.join(tmp, "report.txt")
    cmd = subprocess.list2cmdline([sys.executable, "-I", os.path.abspath(__file__), "--inside", report, tmp]
                                  + sys.argv[1:])
    t0 = time.time()
    ok = k.CreateProcessW(None, ctypes.create_unicode_buffer(cmd), None, None, False, 0x08000000 | 0x00000400,
                          ctypes.create_unicode_buffer(block), ROOT, ctypes.byref(si), ctypes.byref(pi))
    if not ok:
        print("Could not start on the hidden desktop:", ctypes.GetLastError())
        clean_up(tmp)
        return 1
    desk_name = ctypes.create_unicode_buffer(64)
    stolen = []
    while k.WaitForSingleObject(pi.hp, 20) == 0x102:
        # Anything in front must be on the user's own desktop: a window of ours can't be, it lives elsewhere.
        h = u.GetForegroundWindow()
        if h:
            pid = W.DWORD()
            tid = u.GetWindowThreadProcessId(h, ctypes.byref(pid))
            hd = u.GetThreadDesktop(tid)
            if hd and u.GetUserObjectInformationW(hd, 2, desk_name, 128, None) and desk_name.value == DESKTOP:
                if not stolen:
                    stolen.append(time.time() - t0)
        if time.time() - t0 > 1500:
            k.TerminateProcess(pi.hp, 1)
            print("Timed out")
            break
    code = W.DWORD()
    k.GetExitCodeProcess(pi.hp, ctypes.byref(code))
    k.CloseHandle(pi.hp)
    k.CloseHandle(pi.ht)
    u.CloseDesktop(hdesk)
    text = open(report, encoding="utf-8").read() if os.path.exists(report) else "(no report)"
    clean_up(tmp)
    print(text.rstrip())
    after = real_copy()
    bad = [what for what in before if after[what] != before[what]]
    print("Real copy: " + ("FAILED, changed during the run (by this test, or by something else at the same time)"
                           if bad else "unchanged"))
    for what in bad:
        a, b = before[what] or {}, after[what] or {}
        print(f"  {what}: " + "; ".join(f"{n}: {a.get(n, 'not there')} -> {b.get(n, 'not there')}"
                                        for n in sorted({*a, *b}) if a.get(n) != b.get(n))[:1000])
    if os.path.exists(tmp):
        print("Left behind:", tmp)
    print(f"{text.count('PASS  ')} passed, {text.count('FAILED  ')} failed  ({time.time() - t0:.1f} s)")
    print("Foreground: " + ("TAKEN after %.1f s" % stolen[0] if stolen else "never taken (quiet)"))
    return 1 if stolen or bad or code.value != 0 or "FAILED" in text or "PASS  " not in text else 0


# --------------------------------------------------------------------------- #
# Inside (on the hidden desktop): building
# --------------------------------------------------------------------------- #
def built_app() -> str:
    return os.path.abspath(option("--from", os.path.join(ROOT, "dist", REAL)))


def makensis(*args) -> str:
    r = subprocess.run([MAKENSIS, *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                       timeout=600)
    assert r.returncode == 0, f"makensis failed:\n{r.stdout[-3000:]}\n{r.stderr[-1000:]}"
    return r.stdout


def make_setup(tmp: str, app_folder: str, version: str = "", script: str = "") -> str:
    """An installer under the test's name, for the app in this folder."""
    art = os.path.join(tmp, "art-" + (version or "real"))
    r = subprocess.run([sys.executable, os.path.join(ROOT, "installer", "prepare.py"), art, app_folder],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    version = version or r.stdout.strip()
    setup = os.path.join(tmp, f"setup-{version}.exe")
    makensis("/WX", f"/DTESTNAME={APP}", f"/DSRC={app_folder}", f"/DVERSION={version}", f"/DROOT={ROOT}",
             f"/DART={art}", f"/DOUT={setup}",
             os.path.abspath(script or option("--nsi", os.path.join(ROOT, "installer", "YT Downloader.nsi"))))
    return setup


# The stand-in app. It notes "<version> ok" or "<version> broken" in the file named by YTDL_STANDIN; with /HOLD it
# stays open, with a file of _internal in use, until <its exe>.stop appears.
STANDIN = r"""
Unicode true
!include FileFunc.nsh
!include LogicLib.nsh
Name "stand-in"
OutFile "${OUT}"
RequestExecutionLevel user
SilentInstall silent
Section
  StrCpy $2 "broken"
  ClearErrors
  FileOpen $0 "$EXEDIR\_internal\version.txt" r
  FileRead $0 $1
  ${IfNot} ${Errors}
  ${AndIf} $1 == "${VERSION}"
  ${AndIf} ${FileExists} "$EXEDIR\deno.exe"
  ${AndIf} ${FileExists} "$EXEDIR\_internal\lib\zz-last.bin"
  ${AndIf} ${FileExists} "$EXEDIR\Uninstall YT Downloader.exe"
    StrCpy $2 "ok"
  ${EndIf}
  ReadEnvStr $3 YTDL_STANDIN
  FileOpen $4 $3 a
  FileSeek $4 0 END
  FileWrite $4 "${VERSION} $2$\n"
  FileClose $4
  ${GetParameters} $5
  ${If} $5 == "/HOLD"
    ${Do}
      Sleep 100
    ${LoopUntil} ${FileExists} "$EXEPATH.stop"
  ${EndIf}
  FileClose $0
SectionEnd
"""


def make_standin(tmp: str, version: str) -> str:
    folder = os.path.join(tmp, "app-" + version)
    lib = os.path.join(folder, "_internal", "lib")
    os.makedirs(lib)
    script = os.path.join(tmp, "standin.nsi")
    with open(script, "w", encoding="utf-8-sig") as f:
        f.write(STANDIN)
    exe = os.path.join(folder, EXE)
    makensis("/V2", f"/DVERSION={version}", f"/DOUT={exe}", script)
    shutil.copyfile(exe, os.path.join(folder, "deno.exe"))
    with open(os.path.join(folder, "_internal", "version.txt"), "w") as f:
        f.write(version)
    for i in range(400):  # many small ones, so that unpacking takes long enough to be stopped halfway
        with open(os.path.join(lib, f"{i:03}.txt"), "w") as f:
            f.write(f"{version} {i}")
    with open(os.path.join(lib, "zz-last.bin"), "wb") as f:
        f.write(random.Random(version).randbytes(6_000_000))
    return folder


# --------------------------------------------------------------------------- #
# Inside: windows
# --------------------------------------------------------------------------- #
def top_windows() -> list:
    """[(hwnd, title, pid)] of visible top-level windows on this desktop."""
    out = []

    @ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def each(h, _):
        if u.IsWindowVisible(h):
            p = W.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(p))
            out.append((h, window_text(h), p.value))
        return True
    u.EnumWindows(each, 0)
    return out


def window_text(h) -> str:
    buf = ctypes.create_unicode_buffer(1024)
    u.GetWindowTextW(h, buf, 1024)
    return buf.value


def texts_in(dlg) -> list:
    """All visible words of a window."""
    out = []

    @ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def each(h, _):
        if u.IsWindowVisible(h) and window_text(h).strip():
            out.append(window_text(h))
        return True
    u.EnumChildWindows(dlg, each, 0)
    return out


def wait_window(title_start: str, timeout=40.0, not_pid=None, exact=False) -> tuple:
    end = time.time() + timeout
    while time.time() < end:
        for h, t, p in top_windows():
            if (t == title_start if exact else t.startswith(title_start)) and p != not_pid:
                return h, p
        time.sleep(0.2)
    raise AssertionError(f"no window titled {title_start!r}; open: {[t for _, t, _ in top_windows() if t]}")


def button_text(dlg, cid=1) -> str:
    return window_text(u.GetDlgItem(dlg, cid)).replace("&", "")


def wait_button(dlg, words: str, timeout=180.0):
    end = time.time() + timeout
    while time.time() < end:
        if button_text(dlg) == words and u.IsWindowEnabled(u.GetDlgItem(dlg, 1)):
            time.sleep(0.4)  # let the page finish drawing
            return
        time.sleep(0.2)
    raise AssertionError(f"button never said {words!r} (says {button_text(dlg)!r})")


def press(dlg, cid=1):
    u.PostMessageW(dlg, WM_COMMAND, cid, u.GetDlgItem(dlg, cid))


def wait_until(what, timeout=60.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if what():
            return True
        time.sleep(0.1)
    return False


# --------------------------------------------------------------------------- #
# Inside: the quick checks, with the stand-in
# --------------------------------------------------------------------------- #
class Quick:
    """Each check starts with version 1.0.1 installed in a folder of its own."""
    V1, V2 = "1.0.1", "2.0.2"

    def __init__(self, tmp: str):
        self.tmp = tmp
        self.started_file = os.environ["YTDL_STANDIN"]
        self.apps = {v: make_standin(tmp, v) for v in (self.V1, self.V2)}
        self.setups = {self.V1: make_setup(tmp, self.apps[self.V1], self.V1, option("--old-nsi", "")),
                       self.V2: make_setup(tmp, self.apps[self.V2], self.V2)}
        self.payload = {v: content(self.apps[v]) for v in self.apps}
        self.target = ""

    # ---- helpers
    def fresh(self, name: str, install=True):
        self.target = os.path.join(self.tmp, name, "Programs", APP)
        self.exe = os.path.join(self.target, EXE)
        if install:
            code = self.run(self.V1, "/S")
            assert code == 0, f"the first install failed: exit code {code}"
            self.is_whole(self.V1)
        open(self.started_file, "w").close()

    def start(self, version, *switches):
        return subprocess.Popen(f'"{self.setups[version]}" {" ".join(switches)} /D={self.target}')

    def run(self, version, *switches, timeout=120) -> int:
        return self.start(version, *switches).wait(timeout)

    def started(self) -> list:
        with open(self.started_file) as f:
            return f.read().split("\n")[:-1]

    def opened_again(self, version, timeout=20):
        assert wait_until(self.started, timeout), "the app wasn't opened again"
        assert self.started() == [f"{version} ok"], f"the app didn't start well: {self.started()}"
        assert wait_until(lambda: not processes_in(self.exe), 20)
        open(self.started_file, "w").close()

    def is_whole(self, version, leftovers=False):
        """This version, complete, nothing of another one, the entry right, and it starts."""
        now = {n: h for n, h in content(self.target).items() if n not in (UNINST, "mine.txt")}
        if leftovers:
            now = {n: h for n, h in now.items() if not n.startswith("_ytdl_")}
        want = self.payload[version]
        assert now == want, (f"not {version} as it should be: missing {sorted(set(want) - set(now))[:5]}, extra "
                             f"{sorted(set(now) - set(want))[:5]}, different "
                             f"{[n for n in now if n in want and now[n] != want[n]][:5]}")
        assert os.path.isfile(os.path.join(self.target, UNINST)), "no uninstaller"
        entry = reg_values(REGKEY) or {}
        assert entry.get("InstallLocation") == self.target, f"Installed apps entry: {entry}"
        open(self.started_file, "w").close()
        subprocess.run([self.exe], timeout=20)
        assert self.started() == [f"{version} ok"], f"doesn't start: {self.started()}"
        open(self.started_file, "w").close()

    def entry_says(self, version):
        got = (reg_values(REGKEY) or {}).get("DisplayVersion")
        assert got == version, f"Installed apps says {got}, not {version}"

    def then_updates(self):
        """Whatever happened before, the next update works and leaves nothing of it behind."""
        assert self.run(self.V2, "/S") == 0, "the next update failed"
        self.is_whole(self.V2)
        self.entry_says(self.V2)

    def lock(self, *path):
        """Keeps a file open so that nobody else can open, move or delete it."""
        h = k.CreateFileW(os.path.join(self.target, *path), 0x80000000, 0, None, 3, 0, None)
        assert h != NO_FILE, "could not lock"
        return W.HANDLE(h)

    def paused(self, version, point, *switches):
        """Starts an installer that stops at this point, and waits until it is there."""
        flag = self.setups[version] + ".paused"
        if os.path.exists(flag):
            os.remove(flag)
        proc = self.start(version, "/S", f"/PAUSEAT={point}", *switches)
        assert wait_until(lambda: os.path.exists(flag) or proc.poll() is not None), f"never came to point {point}"
        assert proc.poll() is None, f"ended before point {point}"
        time.sleep(0.1)
        return proc

    # ---- checks
    def names(self):
        """The real installer keeps its names, and has none of the test's switches."""
        args = [f"/DVERSION={self.V1}", f"/DROOT={ROOT}", f"/DART={os.path.join(self.tmp, 'art-' + self.V1)}",
                "/DOUT=x.exe"]
        nsi = os.path.join(ROOT, "installer", "YT Downloader.nsi")
        real = makensis("/V4", "/PPO", *args, nsi)
        for line in ('Name "YT Downloader"', r'InstallDir "$LOCALAPPDATA\Programs\YT Downloader"',
                     rf'InstallDirRegKey HKCU "{UNINSTALL_KEYS}\YTDownloader" "InstallLocation"',
                     r'WriteUninstaller "$INSTDIR\_ytdl_new\Uninstall YT Downloader.exe"',
                     r'CreateShortcut "$SMPROGRAMS\YT Downloader.lnk" "$INSTDIR\YT Downloader.exe"',
                     r'CreateShortcut "$DESKTOP\YT Downloader.lnk" "$INSTDIR\YT Downloader.exe"',
                     rf'WriteRegStr HKCU "{UNINSTALL_KEYS}\YTDownloader" "DisplayName" "YT Downloader"',
                     rf'DeleteRegKey HKCU "{UNINSTALL_KEYS}\YTDownloader"'):
            assert line in real, f"the real installer lost: {line}"
        assert "PAUSEAT=" not in real and "NEEDMB=" not in real, "test switches in the real installer"
        test = makensis("/V4", "/PPO", f"/DTESTNAME={APP}", *args, nsi)
        code = [ln for ln in test.splitlines() if re.match(r"\s*(WriteReg|DeleteReg|CreateShortcut|InstallDir)", ln)]
        assert len(code) > 10 and all(APP in ln for ln in code if "EstimatedSize" not in ln or "HKCU" in ln), code
        r = subprocess.run([MAKENSIS, "/V1", f"/DTESTNAME={REAL}", *args, nsi], capture_output=True, timeout=60)
        assert r.returncode != 0, "a test installer could be built under the real name"

    def install(self):
        self.fresh("install")
        self.entry_says(self.V1)
        for s in shortcuts(APP):
            assert os.path.isfile(s), f"no shortcut {s}"
        entry = reg_values(REGKEY)
        assert entry["DisplayName"] == APP and entry["EstimatedSize"] > 5000, entry

    def update_while_open(self):
        """Waits for the app, installs, opens the new version; files that aren't ours stay."""
        self.fresh("open")
        for p in ("mine.txt", os.path.join("_internal", "from the old version.dll")):
            open(os.path.join(self.target, p), "w").close()
        subprocess.Popen([self.exe, "/HOLD"])
        assert wait_until(self.started, 20)
        proc = self.start(self.V2, "/UPDATE")
        time.sleep(3)
        assert proc.poll() is None, "the installer didn't wait for the app"
        assert os.path.isfile(self.exe)
        open(self.started_file, "w").close()
        open(self.exe + ".stop", "w").close()
        assert wait_until(lambda: not processes_in(self.exe), 20)
        os.remove(self.exe + ".stop")
        assert proc.wait(60) == 0
        self.opened_again(self.V2)
        self.is_whole(self.V2)
        self.entry_says(self.V2)
        assert os.path.isfile(os.path.join(self.target, "mine.txt")), "deleted a file that isn't ours"

    def locked(self):
        """A file of the old version stays locked: the old version stays, whole, and opens again."""
        self.fresh("locked")
        h = self.lock("_internal", "lib", "200.txt")
        try:
            code = self.run(self.V2, "/S", "/UPDATE")
            assert code == 3, f"exit code {code}"
            self.opened_again(self.V1)
        finally:
            k.CloseHandle(h)
        self.is_whole(self.V1)
        self.entry_says(self.V1)
        self.then_updates()

    def locked_for_a_moment(self):
        """A virus scanner that lets go after 3 seconds doesn't stop the update."""
        self.fresh("moment")
        h = self.lock("_internal", "lib", "200.txt")
        proc = self.start(self.V2, "/S")
        time.sleep(3)
        assert proc.poll() is None, "gave up at once"
        k.CloseHandle(h)
        assert proc.wait(60) == 0
        self.is_whole(self.V2)

    def locked_page(self):
        """What the user sees: a plain sentence on the installer's own page, then the old version."""
        self.fresh("page")
        h = self.lock("_internal", "lib", "200.txt")
        try:
            proc = self.start(self.V2, "/UPDATE")
            dlg, _ = wait_window(f"Install {APP}", 20)
            wait_button(dlg, "Finish", 60)
            grab(dlg, os.path.join(OUT, "installer-8-update-failed.png"))
            words = " ".join(texts_in(dlg))
            assert "The new version wasn't installed" in words and "works as before" in words, words
            assert "Click Finish to open" in words, words
            assert "is ready" not in words and f"Open {APP}" not in texts_in(dlg), words
            press(dlg)
            assert proc.wait(30) == 3, proc.returncode
            self.opened_again(self.V1)
        finally:
            k.CloseHandle(h)
        self.is_whole(self.V1)

    def killed_unpacking(self):
        self.fresh("unpacking")
        proc = self.start(self.V2, "/S")
        new = os.path.join(self.target, "" if "--nsi" in sys.argv else "_ytdl_new", "_internal", "lib")
        end = time.time() + 30  # no pause between looks: unpacking takes a fraction of a second
        while proc.poll() is None and time.time() < end and not (
                os.path.isfile(os.path.join(new, "050.txt")) and not os.path.isfile(os.path.join(new, "300.txt"))):
            pass
        proc.kill()
        assert proc.wait(10) == 1 and not os.path.isfile(os.path.join(new, "zz-last.bin")), "killed too late"
        self.is_whole(self.V1, leftovers=True)
        self.entry_says(self.V1)
        self.then_updates()

    def killed_in_the_swap(self):
        """Killed between any two renames: until the next start there is no exe (never a half app that starts), and
        that start brings the old version back, even if it then can't install the new one."""
        self.fresh("swap")
        for point in (1, 2, 3, 4, 5, 6, 7):
            proc = self.paused(self.V2, point)
            proc.kill()
            proc.wait(10)
            assert os.path.isfile(self.exe) == (point in (1, 7)), f"point {point}: exe"
            keeps = self.V2 if point == 7 else self.V1  # 7 is after the last rename: the new version is in
            code = self.run(self.V2, "/S", "/NEEDMB=99999999")  # repairs, then finds no room for the new version
            assert code == 3, f"point {point}: exit code {code}"
            self.is_whole(keeps)
            self.entry_says(keeps)
        self.then_updates()

    def killed_in_the_repair(self):
        """The repair itself can be stopped too, and the one after it still works."""
        self.fresh("repair")
        for point in (11, 12):
            proc = self.paused(self.V2, 6)
            proc.kill()
            proc.wait(10)
            proc = self.paused(self.V2, point)
            proc.kill()
            proc.wait(10)
            assert not os.path.isfile(self.exe), f"point {point}: exe"
            assert self.run(self.V2, "/S", "/NEEDMB=99999999") == 3
            self.is_whole(self.V1)

    def killed_first_install(self):
        self.fresh("first", install=False)
        proc = self.paused(self.V1, 5)
        proc.kill()
        proc.wait(10)
        assert self.run(self.V1, "/S") == 0
        self.is_whole(self.V1)
        self.uninstall_now()
        # Killed right after the last rename: the next start makes the entry and shortcuts, with the right version.
        self.fresh("first2", install=False)
        proc = self.paused(self.V1, 7)
        proc.kill()
        proc.wait(10)
        assert reg_values(REGKEY) is None
        assert self.run(self.V2, "/S", "/NEEDMB=99999999") == 3
        self.is_whole(self.V1)
        self.entry_says(self.V1)
        assert all(os.path.isfile(s) for s in shortcuts(APP)), "no shortcuts"

    def file_taken_away(self):
        """A virus scanner removes one new file after it was counted: never swapped in, or swapped back."""
        self.fresh("taken")
        for point, where in ((0, os.path.join("_ytdl_new", "_internal")), (6, "_internal")):
            proc = self.paused(self.V2, point)
            os.remove(os.path.join(self.target, where, "lib", "200.txt"))
            os.remove(self.setups[self.V2] + ".paused")  # go on
            assert proc.wait(60) == 3, f"point {point}: exit code {proc.returncode}"
            self.is_whole(self.V1)
            self.entry_says(self.V1)
        self.then_updates()

    def foreign_files(self):
        """Folders with our names that we didn't make are never emptied, and never taken for ours."""
        self.fresh("foreign")
        mine = [os.path.join(self.target, d, "holiday.txt") for d in ("_ytdl_new", "_ytdl_old")]
        for p in mine:
            os.makedirs(os.path.dirname(p))
            open(p, "w").close()
        assert self.run(self.V2, "/S") == 3
        assert all(os.path.isfile(p) for p in mine), "deleted files that aren't ours"
        self.is_whole(self.V1, leftovers=True)
        subprocess.run([os.path.join(self.target, UNINST), "/S"], timeout=60)
        assert wait_until(lambda: reg_values(REGKEY) is None, 30)
        assert all(os.path.isfile(p) for p in mine), "uninstalling deleted files that aren't ours"
        self.fresh("foreign2", install=False)
        os.makedirs(os.path.join(self.target, "_internal"))
        for p in (os.path.join("_internal", "holiday.txt"), "deno.exe"):
            open(os.path.join(self.target, p), "w").close()
        assert self.run(self.V1, "/S") == 3
        assert sorted(files_in(self.target)) == [os.path.join("_internal", "holiday.txt"), "deno.exe"]

    def given_folder(self):
        """/D= wins over the Installed apps entry: the copy that asked for the update gets it."""
        self.fresh("given")
        entry_copy, moved = self.target, os.path.join(self.tmp, "given", "Moved here", APP)
        shutil.copytree(entry_copy, moved)
        self.target, self.exe = moved, os.path.join(moved, EXE)
        assert self.run(self.V2, "/S", "/UPDATE") == 0
        self.opened_again(self.V2)
        self.is_whole(self.V2)
        self.entry_says(self.V2)
        now = {n: h for n, h in content(entry_copy).items() if n != UNINST}
        assert now == self.payload[self.V1], "the other copy was changed"

    def no_shortcut(self):
        """Windows refuses the shortcut: the user is told, the new version opens, installing again makes it."""
        self.fresh("shortcut")
        lnk = shortcuts(APP)[0]
        os.remove(lnk)
        os.mkdir(lnk)  # a folder in its place
        try:
            proc = self.start(self.V2, "/UPDATE")
            dlg, _ = wait_window(f"Install {APP}", 20)
            wait_button(dlg, "Finish", 60)
            grab(dlg, os.path.join(OUT, "installer-12-no-shortcut.png"))
            assert "didn't allow a shortcut" in " ".join(texts_in(dlg)), texts_in(dlg)
            press(dlg)
            assert proc.wait(30) == 4, proc.returncode
            self.opened_again(self.V2)
        finally:
            os.rmdir(lnk)
        self.then_updates()
        assert os.path.isfile(lnk), "still no shortcut"

    def entry_lost(self):
        """No Installed apps entry, and Windows keeps refusing the shortcut: every start tries again, also after one
        that couldn't finish. The entry of a copy in another folder isn't touched."""
        self.fresh("entry")
        proc = self.paused(self.V2, 7)
        proc.kill()
        proc.wait(10)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REGKEY)
        start_menu, desktop = shortcuts(APP)
        os.remove(start_menu)
        os.remove(desktop)
        os.mkdir(start_menu)  # a folder in its place
        try:
            assert self.run(self.V1, "/S", "/UPDATE", "/NEEDMB=99999999") == 3
            self.opened_again(self.V2)
            assert not os.path.exists(desktop), "an update put a shortcut on the desktop"
        finally:
            os.rmdir(start_menu)
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, REGKEY)  # as if refused as well
        assert self.run(self.V1, "/S", "/NEEDMB=99999999") == 3
        self.is_whole(self.V2)
        self.entry_says(self.V2)
        assert os.path.isfile(start_menu), "no Start menu shortcut"
        os.remove(start_menu)  # the entry is there, the shortcut or the way to remove it isn't
        assert self.run(self.V1, "/S", "/NEEDMB=99999999") == 3
        assert os.path.isfile(start_menu), "no Start menu shortcut beside a good entry"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGKEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, "UninstallString")
        assert self.run(self.V1, "/S", "/NEEDMB=99999999") == 3
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGKEY) as key:
            assert winreg.QueryValueEx(key, "UninstallString")[0]
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGKEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, "InstallLocation", 0, winreg.REG_SZ, r"C:\somewhere else")
            winreg.SetValueEx(key, "DisplayVersion", 0, winreg.REG_SZ, "0.0.1")
        assert self.run(self.V1, "/S", "/NEEDMB=99999999") == 3
        self.entry_says("0.0.1")

    def marker_refused(self):
        """Nothing moves before the installer has marked the folder for the old version as its own."""
        self.fresh("marker")
        proc = self.paused(self.V2, 0)
        marker = os.path.join(self.target, "_ytdl_old", "made by the installer")
        os.makedirs(marker)  # a folder in its place
        os.remove(self.setups[self.V2] + ".paused")  # go on
        assert proc.wait(90) == 3, f"exit code {proc.returncode}"
        os.rmdir(marker)
        self.is_whole(self.V1, leftovers=True)
        self.entry_says(self.V1)
        self.then_updates()

    def write_fails(self):
        """What a disk that fills up while unpacking looks like: Windows refuses to write on in a new file."""
        self.fresh("write")
        proc = self.start(self.V2, "/UPDATE")
        big = os.path.join(self.target, "_ytdl_new", "_internal", "lib", "zz-last.bin")
        h, end = None, time.time() + 30
        while time.time() < end and proc.poll() is None:
            h = k.CreateFileW(big, 0x80000000, 7, None, 3, 0, None)
            if h != NO_FILE:
                size = W.LARGE_INTEGER()
                k.GetFileSizeEx(W.HANDLE(h), ctypes.byref(size))
                if size.value < 6_000_000:
                    break
                k.CloseHandle(W.HANDLE(h))
            h = None
        assert h, "never caught the file while it was written"
        assert k.LockFile(W.HANDLE(h), 0, 0, 0xFFFFFFFF, 0), "could not lock"
        try:
            end = time.time() + 30
            box = None
            while not box and time.time() < end:
                box = next((w for w, _, p in top_windows() if p == proc.pid
                            and "couldn't be written" in " ".join(texts_in(w))), None)
                time.sleep(0.2)
            assert box, "Windows' refusal wasn't noticed"
            grab(box, os.path.join(OUT, "installer-10-write-box.png"))
            press(box, 2)  # its only button, OK
            assert wait_until(lambda: not u.IsWindow(box), 10), "the message didn't close"
            dlg, _ = wait_window(f"Install {APP}", 20)
            assert wait_until(lambda: "wasn't installed" in " ".join(texts_in(dlg)), 20), texts_in(dlg)
            time.sleep(0.4)
            grab(dlg, os.path.join(OUT, "installer-11-write-failed.png"))
            assert "works as before" in " ".join(texts_in(dlg)), texts_in(dlg)
        finally:
            k.CloseHandle(W.HANDLE(h))
        cancel = u.GetDlgItem(dlg, 2)
        press(dlg, 2 if u.IsWindowEnabled(cancel) else 1)
        code = proc.wait(30)
        assert code == 2, f"exit code {code}"
        self.opened_again(self.V1)
        self.is_whole(self.V1)
        self.entry_says(self.V1)
        self.then_updates()

    def no_room(self):
        """Too little space is noticed before anything is written; a first install leaves nothing behind."""
        self.fresh("room")
        assert self.run(self.V2, "/S", "/UPDATE", "/NEEDMB=99999999") == 3
        self.opened_again(self.V1)
        self.is_whole(self.V1)
        self.uninstall_now()
        self.fresh("room2", install=False)
        proc = self.start(self.V1, "/NEEDMB=99999999")
        dlg, _ = wait_window(f"Install {APP}", 20)
        wait_button(dlg, "Install", 30)
        press(dlg)
        wait_button(dlg, "Finish", 60)
        grab(dlg, os.path.join(OUT, "installer-9-no-room.png"))
        words = " ".join(texts_in(dlg))
        assert f"{APP} wasn't installed" in words and "too full" in words, words
        press(dlg)
        assert proc.wait(30) == 3
        assert not os.path.exists(self.target) and reg_values(REGKEY) is None, "a failed first install left things"
        assert not any(os.path.exists(s) for s in shortcuts(APP)) and not self.started()

    def deno_running(self):
        """A leftover deno.exe doesn't stop the update. While it still runs at the next one, that one is refused
        with the installed version untouched; afterwards everything works again."""
        self.fresh("deno")
        deno = os.path.join(self.target, "deno.exe")
        # A program of Windows plays deno: the stand-in keeps its own exe open, which a real program doesn't.
        shutil.copyfile(os.path.join(os.environ["WINDIR"], "System32", "PING.EXE"), deno)
        subprocess.Popen([deno, "-n", "600", "127.0.0.1"], creationflags=0x08000000)
        time.sleep(1)
        assert processes_in(deno), "the deno stand-in didn't stay open"
        assert self.run(self.V2, "/S") == 0
        self.is_whole(self.V2, leftovers=True)
        assert processes_in(self.target), "deno ended: this proves nothing"
        code = self.run(self.V1, "/S")
        assert code == 3, f"exit code {code}"
        self.is_whole(self.V2, leftovers=True)
        self.entry_says(self.V2)
        for pid in processes_in(self.target):
            subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
        assert self.run(self.V2, "/S") == 0
        self.is_whole(self.V2)

    def two_at_once(self):
        self.fresh("two")
        first = self.paused(self.V2, 4)
        assert self.run(self.V2, "/S") == 2, "a second installer ran during the swap"
        assert not os.path.isfile(self.exe), "the second installer touched the files"
        first.kill()
        first.wait(10)
        self.then_updates()

    def uninstall_now(self):
        subprocess.run([os.path.join(self.target, UNINST), "/S"], timeout=60)  # ends at once, a copy does the work
        assert wait_until(lambda: not os.path.exists(os.path.join(self.target, UNINST))
                          and reg_values(REGKEY) is None, 30), "not removed"
        assert not any(os.path.exists(s) for s in shortcuts(APP)), "shortcut left behind"

    def uninstall(self):
        """Removes everything of ours, also what a stopped update left, and nothing else."""
        self.fresh("remove")
        self.paused(self.V2, 1).kill()
        time.sleep(0.5)
        open(os.path.join(self.target, "mine.txt"), "w").close()
        self.uninstall_now()
        assert wait_until(lambda: os.listdir(self.target) == ["mine.txt"], 10), os.listdir(self.target)

    def uninstall_locked(self):
        """A file in use: says so, fails, and can be tried again from Installed apps."""
        self.fresh("remove2")
        h = self.lock("_internal", "lib", "200.txt")
        try:
            proc = subprocess.Popen(f'"{os.path.join(self.target, UNINST)}" _?={self.target}')
            dlg, _ = wait_window(f"Remove {APP}", 30)
            wait_button(dlg, "Remove", 30)
            press(dlg)
            assert wait_until(lambda: "isn't removed completely" in " ".join(texts_in(dlg)), 40), texts_in(dlg)
            time.sleep(0.4)
            grab(dlg, os.path.join(OUT, "installer-13-remove-failed.png"))
            press(dlg, 2 if u.IsWindowEnabled(u.GetDlgItem(dlg, 2)) else 1)
            assert proc.wait(30) == 2, proc.returncode
        finally:
            k.CloseHandle(h)
        self.entry_says(self.V1)
        self.uninstall_now()
        assert wait_until(lambda: not os.path.exists(self.target), 10), os.listdir(self.target)

    CHECKS = ("names", "install", "update_while_open", "locked", "locked_for_a_moment", "locked_page",
              "killed_unpacking", "killed_in_the_swap", "killed_in_the_repair", "killed_first_install",
              "file_taken_away", "foreign_files", "given_folder", "no_shortcut", "entry_lost", "marker_refused",
              "write_fails", "no_room", "deno_running", "two_at_once", "uninstall", "uninstall_locked")
    # With --old-nsi: the ones that ask only the new installer to behave, not the old one or its uninstaller.
    FROM_OLD = ("install", "update_while_open", "locked", "locked_for_a_moment", "locked_page", "killed_unpacking",
                "killed_in_the_swap", "killed_in_the_repair", "file_taken_away", "given_folder", "no_shortcut",
                "marker_refused", "write_fails", "two_at_once")


# --------------------------------------------------------------------------- #
# Inside: the real app, like a person
# --------------------------------------------------------------------------- #
def real_steps(tmp: str, note) -> list:
    setup = make_setup(tmp, built_app())
    target = os.path.join(tmp, "Programs", APP)
    exe, uninst = os.path.join(target, EXE), os.path.join(target, UNINST)
    data = os.path.join(os.environ["APPDATA"], REAL)  # the app's own name for it, in the temporary AppData

    def close_app():
        pids = processes_in(exe)
        for h, t, p in top_windows():
            if (t == REAL or t.startswith(REAL + " ")) and p in pids:
                u.PostMessageW(h, WM_CLOSE, 0, 0)
        assert wait_until(lambda: not processes_in(exe), 30), "the app did not close"

    def install():
        proc = subprocess.Popen(f'"{setup}" /D={target}')  # NSIS wants /D= last and unquoted
        dlg, _ = wait_window(f"Install {APP}")
        wait_button(dlg, "Install", 30)
        grab(dlg, os.path.join(OUT, "installer-1-welcome.png"))
        press(dlg)
        time.sleep(1.0)
        grab(dlg, os.path.join(OUT, "installer-2-installing.png"))
        wait_button(dlg, "Finish")
        grab(dlg, os.path.join(OUT, "installer-3-finish.png"))
        run_box = u.FindWindowExW(dlg, None, "#32770", None)  # the page inside the wizard
        assert run_box, "finish page not found"
        press(dlg)  # Finish, with "Open ..." ticked
        proc.wait(30)
        assert proc.returncode == 0, f"installer exit code {proc.returncode}"
        whole()
        for s in shortcuts(APP):
            assert os.path.isfile(s), f"no shortcut {s}"
        entry = reg_values(REGKEY)
        assert entry["DisplayName"] == APP and entry["InstallLocation"] == target, entry
        assert entry["EstimatedSize"] > 50_000, f"EstimatedSize {entry['EstimatedSize']} KB looks wrong"
        note(f"installed {entry['DisplayVersion']}, {entry['EstimatedSize'] // 1024} MB")

    def whole():
        now = {n: s for n, (s, _) in files_in(target).items() if n != UNINST}
        want = {n: s for n, (s, _) in files_in(built_app()).items()
                if not n.startswith(("settings.json", "queue.json", "crash.log", f"{REAL}.log", "thumbs" + os.sep))}
        assert now == want, f"missing {sorted(set(want) - set(now))[:5]}, extra {sorted(set(now) - set(want))[:5]}"
        assert os.path.isfile(uninst)
        assert os.path.join("_internal", "ffmpeg.exe") in now, "no ffmpeg: picture and sound can't be joined"

    def opened():
        h, pid = wait_window(REAL, 60, exact=True)
        time.sleep(4)  # tour settles
        grab(h, os.path.join(OUT, "installer-4-app-opened.png"))
        settings = os.path.join(data, "settings.json")
        assert os.path.isfile(settings), f"settings not in AppData ({os.listdir(data) if os.path.isdir(data) else '-'})"
        assert not os.path.exists(os.path.join(target, "settings.json")), "settings were written next to the exe"
        with open(os.path.join(data, f"{REAL}.log"), encoding="utf-8") as f:
            log = f.read()
        assert "app update check failed" in log, f"the test's app got online, or never looked:\n{log[-1500:]}"
        close_app()

    def update():
        # A leftover of the old version must go; the user's choices must stay.
        stale = os.path.join(target, "_internal", "from the old version.dll")
        open(stale, "w").close()
        settings = os.path.join(data, "settings.json")
        with open(settings, encoding="utf-8") as f:
            mine = dict(json.load(f), audio_bitrate="192", date_in_name=True)
        with open(settings, "w", encoding="utf-8") as f:
            json.dump(mine, f)
        subprocess.Popen([exe], cwd=target)
        h, old_pid = wait_window(REAL, 60, exact=True)
        time.sleep(2)
        proc = subprocess.Popen(f'"{setup}" /UPDATE /D={target}')
        dlg, _ = wait_window(f"Install {APP}", 20)
        time.sleep(2.5)  # the installer must be waiting for the app, not failing
        assert proc.poll() is None, "the installer gave up while the app was open"
        grab(dlg, os.path.join(OUT, "installer-5-update-waiting.png"))
        close_app()  # what "Restart to update" does right after starting the installer
        proc.wait(180)
        assert proc.returncode == 0, f"update exit code {proc.returncode}"
        h, new_pid = wait_window(REAL, 60, not_pid=old_pid, exact=True)
        note("update installed and the app opened again")
        time.sleep(2)
        close_app()
        assert not os.path.exists(stale), "the update left the old version's files behind"
        whole()
        with open(settings, encoding="utf-8") as f:
            now = json.load(f)
        assert (now.get("audio_bitrate"), now.get("date_in_name")) == ("192", True), f"settings lost: {now}"

    def uninstall():
        subprocess.Popen([uninst])
        dlg, _ = wait_window(f"Remove {APP}", 30)
        wait_button(dlg, "Remove", 30)
        grab(dlg, os.path.join(OUT, "installer-6-remove.png"))
        press(dlg)
        wait_button(dlg, "Close")
        grab(dlg, os.path.join(OUT, "installer-7-removed.png"))
        press(dlg)
        assert wait_until(lambda: not os.path.exists(target), 30), f"left behind: {os.listdir(target)}"
        for s in shortcuts(APP):
            assert not os.path.exists(s), f"shortcut left: {s}"
        assert reg_values(REGKEY) is None, "Installed apps entry left behind"
        assert os.path.isfile(os.path.join(data, "settings.json")), "uninstalling must keep the user's settings"

    return [("install like a person (Install, Finish, Open)", install), ("app opens, settings in AppData", opened),
            ("update while the app is open (/UPDATE)", update), ("remove like a person, nothing left", uninstall)]


def inside(report_path: str, tmp: str) -> int:
    lines = []

    def report():
        with open(report_path, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    def step(name, fn) -> bool:
        t = time.time()
        try:
            fn()
            lines.append(f"PASS  {name}  ({time.time() - t:.1f} s)")
        except Exception:  # noqa: BLE001
            lines.append(f"FAILED  {name}\n{traceback.format_exc()}")
            for pid in processes_in(tmp):  # nothing of this check may get in the way of the next one
                subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True)
        report()
        return not lines[-1].startswith("FAILED")

    try:
        if "--real" in sys.argv:
            for name, fn in real_steps(tmp, lambda s: lines.append("      " + s)):
                if not step(name, fn):
                    break  # each step needs the one before it
        else:
            only = option("--only")
            usual = Quick.FROM_OLD if "--old-nsi" in sys.argv else Quick.CHECKS
            chosen = [c for c in Quick.CHECKS if (c in only.split(",") if only else c in usual)]
            assert chosen, f"no check called {only!r}; there are: {', '.join(Quick.CHECKS)}"
            quick = Quick(tmp)
            for name in chosen:
                step(name, getattr(quick, name))
                if quick.target:
                    shutil.rmtree(os.path.dirname(os.path.dirname(quick.target)), ignore_errors=True)
    except Exception:  # noqa: BLE001
        lines.append(f"FAILED  preparing\n{traceback.format_exc()}")
        report()
    return 0


if __name__ == "__main__":
    k.CreateFileW.restype = ctypes.c_void_p
    k.OpenProcess.restype = W.HANDLE
    if "--inside" in sys.argv:
        i = sys.argv.index("--inside")
        sys.exit(inside(sys.argv[i + 1], sys.argv[i + 2]))
    sys.exit(outside())
