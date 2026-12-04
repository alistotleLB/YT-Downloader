"""Things about the app itself, with no window code: What's new (from CHANGELOG.md), which first-run screen
to show, whether a newer download engine (yt-dlp) or app is out, and fetching the new app's installer. Kept apart so the checks can test it."""
from __future__ import annotations

import json
import os
import re
import sys
import urllib.request
from typing import Optional

PYPI_URL = "https://pypi.org/pypi/yt-dlp/json"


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


def version_tuple(v: str) -> tuple:
    """'2026.01.05' and PyPI's '2026.1.5' compare equal; anything that isn't a number counts as 0."""
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r"[.\-+]", (v or "").strip()) if p)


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


def latest_app_release(repo: str, timeout: float = 10) -> tuple[str, str]:
    """(version, page link) of the newest published release on GitHub. Raises on any problem."""
    info = latest_app_release_info(repo, timeout)
    return info["version"], info["page"]


def latest_app_release_info(repo: str, timeout: float = 10) -> dict:
    """The newest release: version, page link, the installer's download link (or None) and its What's new
    items from the release notes. Raises on any network or format problem."""
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest",
                                 headers={"User-Agent": "YT-Downloader-update-check",
                                          "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https address
        data = json.loads(r.read(2_000_000).decode("utf-8"))
    return parse_release(data, repo)


def parse_release(data: dict, repo: str) -> dict:
    v = str(data["tag_name"]).lstrip("vV")
    if not version_tuple(v):
        raise ValueError(f"unexpected release tag: {data['tag_name']!r}")
    page = str(data.get("html_url") or f"https://github.com/{repo}/releases/latest")
    if not page.startswith("https://github.com/"):
        raise ValueError(f"unexpected release page: {page!r}")
    setup = None
    for a in data.get("assets") or []:
        url = str(a.get("browser_download_url") or "")
        if a.get("name") == SETUP_ASSET and url.startswith(f"https://github.com/{repo}/releases/download/"):
            setup = url
    return {"version": v, "page": page, "setup_url": setup, "notes": release_notes_items(data.get("body") or "")}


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


def download_file(url: str, dest: str, progress=None, timeout: float = 30) -> str:
    """Download url to dest (through dest + ".part", so a half file is never mistaken for a whole one).
    progress(fraction or None) is called as it goes. Raises on any problem."""
    req = urllib.request.Request(url, headers={"User-Agent": "YT-Downloader-updater"})
    part = dest + ".part"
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
        with open(part, "rb") as f:
            head = f.read(2)
        if done < 1_000_000 or head != b"MZ":
            raise OSError("the downloaded file isn't an installer")
        os.replace(part, dest)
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
