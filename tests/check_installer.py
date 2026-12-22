"""The real installer, end to end, without ever interrupting whoever is using the PC.

    .venv\\Scripts\\python.exe tests\\check_installer.py      (build_exe.bat first)

On a separate, invisible Windows desktop it:
  1. runs dist\\release\\YT-Downloader-Setup.exe like a person would (Install, Finish with "Open YT Downloader"),
     into a temporary folder, and checks the app opens and keeps its settings in AppData, not next to the exe;
  2. updates it the way "Restart to update" does (/UPDATE while the app is open, then the app closes) and
     checks the installer waits, installs and opens the app again;
  3. removes it with the uninstaller like a person would, and checks nothing is left: files, shortcuts,
     Installed apps entry.
Screens go to dist\\visual\\installer-*.png. The run fails if any of its windows ever becomes the foreground
window. AppData for the app is a temporary folder, so real settings are never touched. The Start menu and
desktop shortcuts are real for a few seconds (the installer makes them); the uninstaller removes them.
"""
from __future__ import annotations

import ctypes
import ctypes.wintypes as W
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
import winreg

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from visual import _PI, _SI, DESKTOP, OUT, ROOT, grab, k, u  # noqa: E402

SETUP = os.path.join(ROOT, "dist", "release", "YT-Downloader-Setup.exe")
REGKEY = r"Software\Microsoft\Windows\CurrentVersion\Uninstall\YTDownloader"
APP = "YT Downloader"
WM_COMMAND, WM_CLOSE, BM_GETCHECK = 0x0111, 0x0010, 0x00F0


# --------------------------------------------------------------------------- #
# Outside: hidden desktop + foreground watch (same as tests\visual.py)
# --------------------------------------------------------------------------- #
def outside() -> int:
    if not os.path.isfile(SETUP):
        print("Build first: build_exe.bat")
        return 1
    # The test's installer makes the real Start menu and desktop shortcuts and its uninstaller deletes them, so
    # any sign of a real copy stops it: the Installed apps entry, the usual install folder or a shortcut. (On
    # 2026-12-05 a copy whose Installed apps entry was already gone lost its shortcuts to this test.)
    found = []
    try:
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGKEY))
        found.append("its Installed apps entry")
    except OSError:
        pass
    usual = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Programs", APP)
    if os.path.exists(usual):
        found.append(usual)
    for csidl in (0x0002, 0x0010):  # the Start menu's Programs, the desktop
        buf = ctypes.create_unicode_buffer(260)
        ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
        lnk = os.path.join(buf.value, f"{APP}.lnk")
        if os.path.exists(lnk):
            found.append(lnk)
    if found:
        print("YT Downloader is installed on this PC (" + "; ".join(found) + "). This test installs and removes "
              "it and would delete the real shortcuts, so it won't run. Test on a PC without it installed.")
        return 1
    os.makedirs(OUT, exist_ok=True)
    u.CreateDesktopW.restype = W.HANDLE
    hdesk = u.CreateDesktopW(DESKTOP, None, None, 0, 0x10000000, None)
    if not hdesk:
        print("Could not create the hidden desktop:", ctypes.GetLastError())
        return 1
    tmp = tempfile.mkdtemp(prefix="ytdl_installer_")
    appdata = os.path.join(tmp, "appdata")
    os.makedirs(appdata)
    env = dict(os.environ, APPDATA=appdata)  # the app's settings go here, not to the real AppData
    block = "".join(f"{a}={b}\0" for a, b in env.items()) + "\0"
    si = _SI()
    si.cb = ctypes.sizeof(_SI)
    si.lpDesktop = DESKTOP
    pi = _PI()
    report = os.path.join(tmp, "report.txt")
    cmd = subprocess.list2cmdline([sys.executable, "-I", os.path.abspath(__file__), "--inside", report, tmp])
    t0 = time.time()
    ok = k.CreateProcessW(None, ctypes.create_unicode_buffer(cmd), None, None, False, 0x08000000 | 0x00000400,
                          ctypes.create_unicode_buffer(block), ROOT, ctypes.byref(si), ctypes.byref(pi))
    if not ok:
        print("Could not start on the hidden desktop:", ctypes.GetLastError())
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
        if time.time() - t0 > 300:
            k.TerminateProcess(pi.hp, 1)
            print("Timed out")
            break
    code = W.DWORD()
    k.GetExitCodeProcess(pi.hp, ctypes.byref(code))
    k.CloseHandle(pi.hp)
    k.CloseHandle(pi.ht)
    u.CloseDesktop(hdesk)
    text = open(report, encoding="utf-8").read() if os.path.exists(report) else "(no report)"
    shutil.rmtree(tmp, ignore_errors=True)
    print(text.rstrip())
    print(f"Screens saved to {OUT}  ({time.time() - t0:.1f} s)")
    print("Foreground: " + ("TAKEN after %.1f s" % stolen[0] if stolen else "never taken (quiet)"))
    return 1 if stolen or code.value != 0 or "FAILED" in text else 0


# --------------------------------------------------------------------------- #
# Inside (on the hidden desktop)
# --------------------------------------------------------------------------- #
def top_windows() -> list:
    """[(hwnd, title, pid)] of visible top-level windows on this desktop."""
    out = []

    @ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)
    def each(h, _):
        if u.IsWindowVisible(h):
            p = W.DWORD()
            u.GetWindowThreadProcessId(h, ctypes.byref(p))
            buf = ctypes.create_unicode_buffer(256)
            u.GetWindowTextW(h, buf, 256)
            out.append((h, buf.value, p.value))
        return True
    u.EnumWindows(each, 0)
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
    b = u.GetDlgItem(dlg, cid)
    buf = ctypes.create_unicode_buffer(128)
    u.GetWindowTextW(b, buf, 128)
    return buf.value.replace("&", "")


def wait_button(dlg, words: str, timeout=120.0):
    end = time.time() + timeout
    while time.time() < end:
        if button_text(dlg) == words and u.IsWindowEnabled(u.GetDlgItem(dlg, 1)):
            time.sleep(0.4)  # let the page finish drawing
            return
        time.sleep(0.2)
    raise AssertionError(f"button never said {words!r} (says {button_text(dlg)!r})")


def press(dlg, cid=1):
    u.PostMessageW(dlg, WM_COMMAND, cid, u.GetDlgItem(dlg, cid))


def processes_of(exe: str) -> list:
    r = subprocess.run(["powershell", "-NoProfile", "-Command",
                        f"(Get-Process | Where-Object {{ $_.Path -eq '{exe}' }}).Id"],
                       capture_output=True, text=True, timeout=60)
    return [int(x) for x in r.stdout.split()]


def wait_gone(path, timeout=60.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if not os.path.exists(path):
            return True
        time.sleep(0.3)
    return False


def inside(report_path: str, tmp: str) -> int:
    lines = []
    target = os.path.join(tmp, "Programs", APP)
    exe = os.path.join(target, f"{APP}.exe")
    uninst = os.path.join(target, f"Uninstall {APP}.exe")
    data = os.path.join(os.environ["APPDATA"], APP)
    shortcuts = []
    for csidl in (0x0002, 0x0010):  # the Start menu's Programs, the desktop (where the installer puts them)
        buf = ctypes.create_unicode_buffer(260)
        ctypes.windll.shell32.SHGetFolderPathW(None, csidl, None, 0, buf)
        shortcuts.append(os.path.join(buf.value, f"{APP}.lnk"))

    def step(name, fn):
        try:
            fn()
            lines.append(f"PASS  {name}")
        except Exception:  # noqa: BLE001
            lines.append(f"FAILED  {name}\n{traceback.format_exc()}")
            raise

    def close_app():
        for h, t, p in top_windows():
            if (t == APP or t.startswith(APP + " ")) and p in processes_of(exe):
                u.PostMessageW(h, WM_CLOSE, 0, 0)
        end = time.time() + 30
        while processes_of(exe) and time.time() < end:
            time.sleep(0.5)
        assert not processes_of(exe), "the app did not close"

    def install():
        proc = subprocess.Popen(f'"{SETUP}" /D={target}')  # NSIS wants /D= last and unquoted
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
        press(dlg)  # Finish, with "Open YT Downloader" ticked
        proc.wait(30)
        assert proc.returncode == 0, f"installer exit code {proc.returncode}"
        assert os.path.isfile(exe) and os.path.isfile(uninst) and os.path.isfile(os.path.join(target, "deno.exe"))
        for s in shortcuts:
            assert os.path.isfile(s), f"no shortcut {s}"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGKEY) as key:
            assert winreg.QueryValueEx(key, "DisplayName")[0] == APP
            assert winreg.QueryValueEx(key, "InstallLocation")[0].rstrip("\\") == target
            size = winreg.QueryValueEx(key, "EstimatedSize")[0]
            assert size > 50_000, f"EstimatedSize {size} KB looks wrong"
            lines.append(f"      installed {winreg.QueryValueEx(key, 'DisplayVersion')[0]}, {size // 1024} MB")

    def opened():
        h, pid = wait_window(APP, 40, exact=True)
        time.sleep(4)  # tour settles
        grab(h, os.path.join(OUT, "installer-4-app-opened.png"))
        settings = os.path.join(data, "settings.json")
        assert os.path.isfile(settings), f"settings not in AppData ({os.listdir(data) if os.path.isdir(data) else '-'})"
        assert not os.path.exists(os.path.join(target, "settings.json")), "settings were written next to the exe"
        assert os.path.isfile(os.path.join(data, f"{APP}.log")), "no log in AppData"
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
        h, old_pid = wait_window(APP, 40, exact=True)
        time.sleep(2)
        proc = subprocess.Popen(f'"{SETUP}" /UPDATE /D={target}')
        dlg, _ = wait_window(f"Install {APP}", 20)
        time.sleep(2.5)  # the installer must be waiting for the app, not failing
        assert proc.poll() is None, "the installer gave up while the app was open"
        grab(dlg, os.path.join(OUT, "installer-5-update-waiting.png"))
        close_app()  # what "Restart to update" does right after starting the installer
        proc.wait(120)
        assert proc.returncode == 0, f"update exit code {proc.returncode}"
        h, new_pid = wait_window(APP, 40, not_pid=old_pid, exact=True)
        lines.append("      update installed and the app opened again")
        time.sleep(2)
        close_app()
        assert not os.path.exists(stale), "the update left the old version's files behind"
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
        assert wait_gone(target, 30), f"left behind: {os.listdir(target) if os.path.isdir(target) else ''}"
        for s in shortcuts:
            assert not os.path.exists(s), f"shortcut left: {s}"
        try:
            winreg.CloseKey(winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGKEY))
            raise AssertionError("Installed apps entry left behind")
        except OSError:
            pass
        assert os.path.isfile(os.path.join(data, "settings.json")), "uninstalling must keep the user's settings"

    try:
        step("install like a person (Install, Finish, Open)", install)
        step("app opens, settings in AppData", opened)
        step("update while the app is open (/UPDATE)", update)
        step("remove like a person, nothing left", uninstall)
    except Exception:  # noqa: BLE001
        # Leave the PC clean even when a step failed.
        where = target
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, REGKEY) as key:
                where = winreg.QueryValueEx(key, "InstallLocation")[0]
        except OSError:
            pass
        for pid in processes_of(os.path.join(where, f"{APP}.exe")):
            subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True)
        left = os.path.join(where, f"Uninstall {APP}.exe")
        if os.path.isfile(left):
            subprocess.run([left, "/S"], timeout=60)
            wait_gone(left, 30)
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    if "--inside" in sys.argv:
        i = sys.argv.index("--inside")
        sys.exit(inside(sys.argv[i + 1], sys.argv[i + 2]))
    sys.exit(outside())
