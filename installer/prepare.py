"""Get the installer ready to build: draws its pictures in the app's colours and prints the app's version.

    .venv\\Scripts\\python.exe installer\\prepare.py <out folder> [<app folder>]

Writes welcome.bmp (left side of the first and last pages) and header.bmp (top right of the other pages)
into <out folder>, at twice the size Windows shows them so they stay sharp on high-DPI screens.
Also writes payload.nsh: how many files and bytes the built app (dist\\YT Downloader, or <app folder>) has, so the
installer can tell whether it unpacked all of it. Fails when the built app isn't complete.
Prints APP_VERSION from app.py (the one place it's written) for build_exe.bat to hand to makensis.
"""
from __future__ import annotations

import os
import re
import sys

from PIL import Image, ImageDraw, ImageFont

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BG, CARD, BORDER, ACCENT, TEXT, MUTED = "#141619", "#1C1F21", "#2B2E31", "#FFB020", "#F2F3F5", "#8E939B"
FONTS = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")


def icon(size: int) -> Image.Image:
    ico = Image.open(os.path.join(ROOT, "assets", "icon.ico"))
    ico.size = (256, 256)
    return ico.convert("RGBA").resize((size, size), Image.LANCZOS)


def font(bold: bool, size: int):
    try:
        return ImageFont.truetype(os.path.join(FONTS, "segoeuib.ttf" if bold else "segoeui.ttf"), size)
    except OSError:
        return ImageFont.load_default()


def welcome(path: str, version: str) -> None:
    w, h = 328, 628  # 2 x 164 x 314
    img = Image.new("RGB", (w, h), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([w - 2, 0, w, h], fill=BORDER)  # quiet edge against the page text
    ic = icon(128)
    img.paste(ic, (40, 92), ic)
    d.text((40, 250), "YT Downloader", font=font(True, 34), fill=TEXT)
    d.text((40, 300), "Paste a link, pick a\nversion, download.", font=font(False, 24), fill=MUTED, spacing=8)
    d.rounded_rectangle([40, 400, 40 + 56, 406], radius=3, fill=ACCENT)
    d.text((40, h - 70), f"Version {version}", font=font(False, 20), fill=MUTED)
    img.save(path, "BMP")


def header(path: str) -> None:
    w, h = 300, 114  # 2 x 150 x 57
    img = Image.new("RGB", (w, h), BG)
    ic = icon(76)
    img.paste(ic, (w - 76 - 24, (h - 76) // 2), ic)
    img.save(path, "BMP")


def app_version() -> str:
    with open(os.path.join(ROOT, "app.py"), encoding="utf-8") as f:
        m = re.search(r'^APP_VERSION = "(\d+\.\d+\.\d+)"', f.read(), re.M)
    if not m:
        raise SystemExit("APP_VERSION not found in app.py")
    return m.group(1)


def payload(app: str, path: str) -> None:
    """Counts exactly what the .nsi packs: the exe, deno.exe and _internal."""
    files = [os.path.join(app, "YT Downloader.exe"), os.path.join(app, "deno.exe")]
    lib = [os.path.join(d, f) for d, _, names in os.walk(os.path.join(app, "_internal")) for f in names]
    missing = [f for f in files if not os.path.isfile(f)] + ([] if lib else [os.path.join(app, "_internal")])
    if missing:
        raise SystemExit("The built app isn't complete, missing: " + ", ".join(missing))
    exe, deno = map(os.path.getsize, files)
    with open(path, "w", encoding="ascii") as f:
        f.write(f"!define EXE_BYTES {exe}\n!define DENO_BYTES {deno}\n"
                f"!define LIB_FILES {len(lib)}\n!define LIB_BYTES {sum(map(os.path.getsize, lib))}\n")


def main(argv) -> int:
    out = argv[0] if argv else os.path.join(ROOT, "build", "installer")
    os.makedirs(out, exist_ok=True)
    v = app_version()
    payload(argv[1] if len(argv) > 1 else os.path.join(ROOT, "dist", "YT Downloader"), os.path.join(out, "payload.nsh"))
    welcome(os.path.join(out, "welcome.bmp"), v)
    header(os.path.join(out, "header.bmp"))
    print(v)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
