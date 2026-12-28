"""Things about the app itself, with no window code: What's new (from CHANGELOG.md), which first-run screen
to show, whether a newer download engine (yt-dlp) or app is out, fetching the new app's installer, and whether
run.bat's private environment is complete. Kept apart so the checks can test it; only the standard library at the top."""
from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from typing import Optional

PYPI_URL = "https://pypi.org/pypi/yt-dlp/json"
GENERAL = "General performance and stability improvements."


def changelog_path(app_dir: str) -> str:
    """CHANGELOG.md sits next to app.py, or inside the exe's bundle (build_exe.bat adds it with --add-data)."""
    return os.path.join(getattr(sys, "_MEIPASS", app_dir), "CHANGELOG.md")


def read_changelog(app_dir: str) -> str:
    try:
        with open(changelog_path(app_dir), "r", encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def changelog_sections(text: str) -> list[tuple[str, str, list[tuple[str, str]]]]:
    """[(version, date, [(name, what it does), ...]), ...], newest first. A line "- **Name:** text" gives
    (name, text); a plain "- text" gives ("", text)."""
    out: list[tuple[str, str, list[tuple[str, str]]]] = []
    for line in text.splitlines():
        m = re.match(r"^##\s+(\d+\.\d+\.\d+)\s*(?:\((.*?)\))?", line)
        if m:
            out.append((m.group(1), m.group(2) or "", []))
            continue
        m = re.match(r"^\s*[-*]\s+(.*\S)", line)
        if m and out:
            item = m.group(1)
            b = re.match(r"^\*\*(.+?):?\*\*:?\s*(.*)$", item)
            out[-1][2].append((b.group(1).rstrip(":"), b.group(2)) if b else ("", item))
    return out


def whats_new(text: str, version: str) -> list[tuple[str, str]]:
    for v, _date, items in changelog_sections(text):
        if v == version:
            return items
    return []


def is_general(name: str, text: str) -> bool:
    return not name and text.lower().startswith("general performance")


def changes_between(text: str, since: Optional[str], upto: str) -> tuple[list, bool]:
    """Every version after `since` up to `upto`, newest first, as ([(version, items), ...], general). At most 5
    items each; the "General performance…" lines are taken out, and `general` says to show it once at the end.
    Without `since`: only `upto` itself."""
    found, general = [], False
    for v, _date, items in changelog_sections(text):
        if is_newer(v, upto) or (not is_newer(v, since) if since else v != upto):
            continue
        kept = [(n, t) for n, t in items if not is_general(n, t)]
        general = general or len(kept) != len(items)
        if kept:
            found.append((v, kept[:5]))
    found.sort(key=lambda s: version_tuple(s[0]), reverse=True)
    return found, general or not found


def looks_like_version(v) -> bool:
    return isinstance(v, str) and re.fullmatch(r"[0-9]{1,9}\.[0-9]{1,9}\.[0-9]{1,9}", v) is not None


def version_tuple(v: str) -> tuple:
    """'2026.01.05' and PyPI's '2026.1.5' compare equal; anything that isn't a number counts as 0."""
    # Only short plain digits are read: int() refuses "²" and very long numbers, and a damaged settings file
    # must not keep the app from opening.
    return tuple(int(p) if p.isascii() and p.isdigit() and len(p) < 20 else 0
                 for p in re.split(r"[.\-+]", (v or "").strip()) if p)


def is_newer(latest: str, installed: str) -> bool:
    return version_tuple(latest) > version_tuple(installed)


def latest_engine_version(timeout: float = 10) -> str:
    """The newest yt-dlp on PyPI. Raises on any network or format problem (the caller says "couldn't check")."""
    req = urllib.request.Request(PYPI_URL, headers={"User-Agent": "YT-Downloader-update-check"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https address
        data = json.loads(r.read(2_000_000).decode("utf-8"))
    v = str(data["info"]["version"])
    if not version_tuple(v):
        raise ValueError(f"unexpected version from PyPI: {v!r}")
    return v


SETUP_ASSET = "YT-Downloader-Setup.exe"  # the installer attached to every release
UNINSTALLER = "Uninstall YT Downloader.exe"  # written next to the exe by the installer only


def is_installed(app_dir: str) -> bool:
    """True for a copy put there by the installer (it can update itself); False for the portable zip."""
    return os.path.isfile(os.path.join(app_dir, UNINSTALLER))


class NoRelease(Exception):
    """GitHub has no published release (any more)."""


def latest_app_release_info(repo: str, timeout: float = 10) -> dict:
    """The newest release: see parse_release. NoRelease when there is none; anything else that raises is a
    network or format problem."""
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest",
                                 headers={"User-Agent": "YT-Downloader-update-check",
                                          "Accept": "application/vnd.github+json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https address
            data = json.loads(r.read(2_000_000).decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            raise NoRelease() from e
        raise
    return parse_release(data, repo)


def parse_release(data: dict, repo: str) -> dict:
    """Version, tag, page link, What's new items from the release notes, and the installer's download link with
    the checksum ("sha256:...") and size GitHub gives for it (each None when missing)."""
    tag = str(data["tag_name"])
    v = tag[1:] if tag[:1] in ("v", "V") else tag
    if not looks_like_version(v):  # it also ends up in a file name
        raise ValueError(f"unexpected release tag: {tag!r}")
    page = str(data.get("html_url") or f"https://github.com/{repo}/releases/latest")
    if not page.startswith("https://github.com/"):
        raise ValueError(f"unexpected release page: {page!r}")
    setup = digest = size = None
    for a in data.get("assets") or []:
        url = str(a.get("browser_download_url") or "")
        if a.get("name") == SETUP_ASSET and url.startswith(f"https://github.com/{repo}/releases/download/"):
            setup = url
            d = str(a.get("digest") or "").lower()
            digest = d if re.fullmatch(r"sha256:[0-9a-f]{64}", d) else None
            n = a.get("size")
            size = n if isinstance(n, int) and n > 0 else None
    return {"version": v, "tag": tag, "page": page, "setup_url": setup, "digest": digest, "size": size,
            "notes": release_notes_items(data.get("body") or "")}


def fetch_changelog(repo: str, tag: str, timeout: float = 10, limit: int = 300_000) -> str:
    """CHANGELOG.md as it is at a release's tag. Raises on any problem, also when it is too big or too slow."""
    req = urllib.request.Request(f"https://raw.githubusercontent.com/{repo}/{tag}/CHANGELOG.md",
                                 headers={"User-Agent": "YT-Downloader-update-check"})
    end, data = time.monotonic() + timeout, b""
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https address
        while True:
            chunk = r.read(16 * 1024)
            if not chunk:
                return data.decode("utf-8")
            data += chunk
            if len(data) > limit or time.monotonic() > end:
                raise OSError("the changelog is too big or comes too slowly")


def release_changes(repo: str, release: dict, installed: str) -> Optional[tuple[list, bool]]:
    """What an update brings: every version after the installed one, from the new version's own CHANGELOG.md
    (the release notes if that can't be read), as changes_between returns it. None: nothing to show."""
    version = release["version"]
    try:
        text = fetch_changelog(repo, release["tag"])
        if any(v == version for v, _d, _i in changelog_sections(text)):
            return changes_between(text, installed, version)
    except Exception:  # noqa: BLE001 - the release notes will do
        pass
    notes = release.get("notes") or []
    if not notes:
        return None
    kept = [(n, t) for n, t in notes if not is_general(n, t)]
    return ([(version, kept)] if kept else []), len(kept) != len(notes) or not kept


def release_notes_items(body: str) -> list[tuple[str, str]]:
    """The "- **Name:** text" lines under the release notes' "What's new" heading, as (name, text)."""
    items: list[tuple[str, str]] = []
    inside = False
    for line in body.splitlines():
        h = re.match(r"^#{1,6}\s+(.*)", line)
        if h:
            inside = h.group(1).strip().lower().startswith("what's new")
            continue
        m = re.match(r"^\s*[-*]\s+(.*\S)", line)
        if inside and m:
            b = re.match(r"^\*\*(.+?):?\*\*:?\s*(.*)$", m.group(1))
            items.append((b.group(1).rstrip(":"), b.group(2)) if b else ("", m.group(1)))
    return items[:5]


class Damaged(OSError):
    """The installer is not the file GitHub described."""


class Superseded(Exception):
    """A newer download took this one's place."""


def installer_path(folder: str, version: str) -> str:
    return os.path.join(folder, f"YT-Downloader-Setup-{version}.exe")


def _check_installer(path: str, digest: Optional[str], size: Optional[int]) -> None:
    """Raise unless `path` is a whole Windows program and, where GitHub told, has that size and checksum."""
    have = os.path.getsize(path)
    if size and have != size:
        raise Damaged(f"the installer is {have} bytes, not {size}")
    sha = hashlib.sha256()
    with open(path, "rb") as f:
        head = f.read(2)
        sha.update(head)
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            sha.update(chunk)
    if digest and "sha256:" + sha.hexdigest() != digest:
        raise Damaged("the installer's checksum doesn't match")
    if have < 1_000_000 or head != b"MZ":
        raise OSError("the downloaded file isn't an installer")


def verify_installer(path: str, digest: Optional[str], size: Optional[int] = None) -> bool:
    """May this file be run? Only with GitHub's SHA-256 to compare: without one the answer is no."""
    if not digest:
        return False
    try:
        _check_installer(path, digest, size)
        return True
    except OSError:
        return False


def remove_old_installers(folder: str, keep: Optional[str] = None) -> list[str]:
    """Remove earlier updates' installers and half downloads from `folder`, except `keep` (and its .part).
    Only our own exact names; best effort (one that is running or being written stays)."""
    ours = re.compile(r"YT-Downloader-Setup-\d+\.\d+\.\d+\.exe(\.[0-9a-f]+)?(\.part)?")
    keep_name = os.path.basename(keep) if keep else None
    removed = []
    try:
        names = os.listdir(folder)
    except OSError:
        return removed
    for name in names:
        if not ours.fullmatch(name) or (keep_name and name.startswith(keep_name)):
            continue
        try:
            os.remove(os.path.join(folder, name))
            removed.append(name)
        except OSError:
            pass
    return removed


def download_file(url: str, dest: str, progress=None, timeout: float = 30, digest: Optional[str] = None,
                  size: Optional[int] = None, publish=os.replace) -> str:
    """Download url to dest (through a .part file, so a half file is never mistaken for a whole one).
    progress(fraction or None) is called as it goes. Raises on any problem; Damaged when the file doesn't match
    the size or checksum given. publish(part, dest) puts the checked file in its place."""
    req = urllib.request.Request(url, headers={"User-Agent": "YT-Downloader-updater"})
    part = f"{dest}.{os.urandom(3).hex()}.part"  # its own name: a superseded download may still be writing
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r, open(part, "wb") as f:  # noqa: S310
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            while True:
                chunk = r.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                done += len(chunk)
                if progress:
                    progress(done / total if total else None)
        if total and done != total:
            raise OSError(f"download stopped early ({done} of {total} bytes)")
        _check_installer(part, digest, size)
        publish(part, dest)
        return dest
    except BaseException:
        try:
            os.remove(part)
        except OSError:
            pass
        raise


def startup_screen(settings: dict, had_settings_file: bool, app_version: str) -> Optional[str]:
    """What to show once at start: "tour" on a fresh install, "whats_new" the first time a new version opens,
    otherwise None. Never both: a fresh install gets the tour and no What's new."""
    if not had_settings_file and not settings.get("tour_seen"):
        return "tour"
    last = settings.get("last_version_seen")
    if isinstance(last, str) and not is_newer(app_version, last):
        return None
    return "whats_new"  # an older version, or a file from before 1.5.0 (no field yet)


# --------------------------------------------------------------------------- #
# run.bat's private environment (.venv)
# --------------------------------------------------------------------------- #
SETUP_IMPORTS = ("yt_dlp", "customtkinter", "PIL.Image", "imageio_ffmpeg")


def lock_setup(venv: str) -> Optional[int]:
    """The lock on .venv that run.bat holds while it checks, sets up or updates it (it redirects a handle to the
    file "<venv>.lock", which no one else can then write). Returns a handle for unlock_setup, or None when it can't
    be had (someone else holds it, or the file can't be written): then .venv must be left as it is."""
    if sys.platform != "win32":
        return 0
    import ctypes
    from ctypes import wintypes as W

    k = ctypes.WinDLL("kernel32")
    k.CreateFileW.restype = W.HANDLE
    k.CreateFileW.argtypes = [W.LPCWSTR, W.DWORD, W.DWORD, ctypes.c_void_p, W.DWORD, W.DWORD, W.HANDLE]
    # write access, others may only read, open or create; not inherited by what we start
    h = k.CreateFileW(venv + ".lock", 0x40000000, 1, None, 4, 0x80, None)
    return None if h == W.HANDLE(-1).value else h


def unlock_setup(handle: Optional[int]) -> None:
    if handle:
        import ctypes
        from ctypes import wintypes as W

        k = ctypes.WinDLL("kernel32")
        k.CloseHandle.argtypes = [W.HANDLE]
        k.CloseHandle(handle)


def setup_problems(requirements: str, pins: bool = True) -> list[str]:
    """What is missing or wrong here for this requirements.txt; [] when all is well. pins=False skips the
    version pins (enough to start the app when new ones can't be installed right now)."""
    import importlib
    from importlib import metadata

    problems = []
    with open(requirements, encoding="utf-8") as f:
        lines = [line.split("#")[0].strip() for line in f]
    for line in filter(None, lines):
        m = re.match(r"([A-Za-z0-9_.\-]+)(?:\[[^\]]*\])?(?:==([^\s;]+))?", line)
        if not m:
            continue
        name, pin = m.group(1), m.group(2)
        try:
            have = metadata.version(name)
        except metadata.PackageNotFoundError:
            problems.append(f"{name} is not installed")
            continue
        if pins and pin and have != pin:
            problems.append(f"{name} is {have}, requirements.txt says {pin}")
        if pins and name == "deno" and not os.path.isfile(os.path.join(sys.prefix, "Scripts", "deno.exe")):
            problems.append("deno.exe is missing")  # the package can look installed without its program
    for module in SETUP_IMPORTS:
        try:
            loaded = importlib.import_module(module)
            if module == "imageio_ffmpeg":
                loaded.get_ffmpeg_exe()
        except Exception as e:  # noqa: BLE001 - half installed, wrong Python, missing Tk: all "doesn't load"
            problems.append(f"{module} doesn't load ({e})")
    return problems


# The ffmpeg that goes into the build, as tools\\ffmpeg.exe. The one inside imageio-ffmpeg is older: 9.1 fixed
# CVE-2026-107678 and CVE-2026-125183.
FFMPEG = ("9.1", "ed8f66cb877087a96f5bbb40a2944f0e764f2ad8870d5cb647360d912e62bc07",
          "https://github.com/GyanD/codexffmpeg/releases/download/9.1/ffmpeg-9.1-essentials_build.7z")


def ffmpeg_problem(path: str) -> str:
    """Why this file can't go into the build, or ""."""
    version, digest, url = FFMPEG
    try:
        with open(path, "rb") as f:
            if hashlib.file_digest(f, "sha256").hexdigest() == digest:
                return ""
        why = f"{path} is not the ffmpeg {version} this version was tested with."
    except OSError:
        why = f"{path} is missing."
    return f"{why}\n  Take bin\\ffmpeg.exe out of {url}"


if __name__ == "__main__" and sys.argv[1:2] == ["ffmpeg-check"]:  # build_exe.bat: ffmpeg-check tools\ffmpeg.exe
    problem = ffmpeg_problem(sys.argv[2])
    if problem:
        print("  " + problem)
    sys.exit(1 if problem else 0)
if __name__ == "__main__" and sys.argv[1:2] == ["setup-check"]:
    # run.bat and build_exe.bat: python appinfo.py setup-check requirements.txt [imports]
    found = setup_problems(sys.argv[2], pins="imports" not in sys.argv[3:])
    for problem in found:
        print("  " + problem)
    sys.exit(1 if found else 0)
