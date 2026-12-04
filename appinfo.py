"""Things about the app itself, with no window code: What's new (from CHANGELOG.md), which first-run screen
to show, and whether a newer download engine (yt-dlp) is out. Kept apart so the checks can test it."""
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


def latest_app_release(repo: str, timeout: float = 10) -> tuple[str, str]:
    """(version, page link) of the newest published release on GitHub. Raises on any problem."""
    req = urllib.request.Request(f"https://api.github.com/repos/{repo}/releases/latest",
                                 headers={"User-Agent": "YT-Downloader-update-check",
                                          "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https address
        data = json.loads(r.read(2_000_000).decode("utf-8"))
    v = str(data["tag_name"]).lstrip("vV")
    if not version_tuple(v):
        raise ValueError(f"unexpected release tag: {data['tag_name']!r}")
    page = str(data.get("html_url") or f"https://github.com/{repo}/releases/latest")
    if not page.startswith("https://github.com/"):
        raise ValueError(f"unexpected release page: {page!r}")
    return v, page


def startup_screen(settings: dict, had_settings_file: bool, app_version: str) -> Optional[str]:
    """What to show once at start: "tour" on a fresh install, "whats_new" the first time a new version opens,
    otherwise None. Never both: a fresh install gets the tour and no What's new."""
    if not had_settings_file and not settings.get("tour_seen"):
        return "tour"
    last = settings.get("last_version_seen")
    if isinstance(last, str) and not is_newer(app_version, last):
        return None
    return "whats_new"  # an older version, or a file from before 1.5.0 (no field yet)
