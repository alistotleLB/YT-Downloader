"""A small website on this PC with videos in pieces, for checks that use the app as a person does. No internet.

Each video is offered in two sizes with the sound in a stream of its own, as on YouTube, so a download has to choose,
fetch and join. hold(2) gives out the first two pieces of each stream and keeps the rest waiting until go_on(): a
download can then be paused or closed halfway for certain, however fast the PC is.
"""
from __future__ import annotations

import http.server
import os
import re
import subprocess
import threading
import urllib.parse

NW = {"creationflags": 0x08000000, "capture_output": True}


class Website:
    SIZES = (180, 360)

    def __init__(self, folder: str, ffmpeg: str):
        self.folder, self.ffmpeg = folder, ffmpeg
        self.asked: list = []  # every piece that was asked for: "name/180-00001.m4s"
        self.sent: list = []  # every piece that was given out completely
        self.waiting = 0  # pieces that are being kept waiting right now
        self._lock, self._go, self._first = threading.Lock(), threading.Event(), 0
        self._go.set()
        os.makedirs(folder, exist_ok=True)
        site = self

        class Handler(http.server.SimpleHTTPRequestHandler):
            extensions_map = {"": "application/octet-stream", ".mpd": "application/dash+xml", ".m4s": "video/mp4"}

            def __init__(self, *a, **k):
                super().__init__(*a, directory=folder, **k)

            def log_message(self, *a):
                pass

            def do_GET(self):
                piece = self.path.endswith(".m4s") and urllib.parse.unquote(self.path).strip("/")
                if piece:
                    site._piece(piece)
                super().do_GET()
                if piece:
                    site.sent.append(piece)
        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self._server.daemon_threads = True
        self._server.handle_error = lambda *a: None  # a download that was stopped doesn't wait for its answer
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def _piece(self, name):
        with self._lock:
            self.asked.append(name)
            wait = not self._go.is_set() and int(re.search(r"(\d+)\.m4s$", name).group(1)) > self._first
            self.waiting += wait
        if wait:
            self._go.wait(120)
            with self._lock:
                self.waiting -= 1

    def hold(self, first: int) -> None:
        self._first = first
        self._go.clear()

    def go_on(self) -> None:
        self._go.set()

    def add(self, name: str, seconds: int) -> str:
        """Make a video of this length, in pieces of one second. Returns its link; `name` becomes its title."""
        d = os.path.join(self.folder, name)
        os.mkdir(d)
        args = []
        for h in self.SIZES:
            args += ["-f", "lavfi", "-i", f"testsrc=duration={seconds}:size={h * 16 // 9}x{h}:rate=25"]
        args += ["-f", "lavfi", "-i", f"sine=duration={seconds}"]
        for i in range(len(self.SIZES) + 1):
            args += ["-map", str(i)]
        # Named by what is in them: 180-00001.m4s, 360-00001.m4s, sound-00001.m4s
        streams = [str(h) for h in self.SIZES] + ["sound"]
        subprocess.run([self.ffmpeg, "-y", *args, "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-g", "25",
                        "-c:a", "aac", "-f", "dash", "-seg_duration", "1", "-use_template", "1", "-use_timeline", "0",
                        "-adaptation_sets", "id=0,streams=v id=1,streams=a", "-init_seg_name", "$RepresentationID$-init.mp4",
                        "-media_seg_name", "$RepresentationID$-$Number%05d$.m4s", "v.mpd"], cwd=d, check=True, **NW)
        for i, what in enumerate(streams):
            for f in os.listdir(d):
                if f.startswith(f"{i}-"):
                    os.rename(os.path.join(d, f), os.path.join(d, what + f[len(str(i)):]))
        q = urllib.parse.quote(name)
        with open(os.path.join(d, "v.mpd"), encoding="utf-8") as f:
            text = f.read()
        for i, what in enumerate(streams):
            text = text.replace(f'<Representation id="{i}"', f'<Representation id="{what}"')
        text = re.sub(r'(initialization|media)="', rf'\1="{q}/', text)
        with open(os.path.join(self.folder, name + ".mpd"), "w", encoding="utf-8") as f:
            f.write(text)
        return f"http://127.0.0.1:{self._server.server_address[1]}/{q}.mpd"


def what_is_in(path: str, ffmpeg: str) -> dict:
    """What a player would show of a finished video: {"height", "picture", "sound"}, the last two in seconds. Counted are
    the frames and the sound that really come out, not the times written in the file, so a hole in the middle or one of
    the two stopping early shows. 0: not there, or damaged."""
    def decoded(*how):
        p = subprocess.run([ffmpeg, "-hide_banner", "-xerror", "-i", path, *how], **NW)
        return p.stdout if not p.returncode else b"", p.stderr.decode("utf-8", "replace")
    tiny = 8 * 8  # bytes of one frame, made that small and grey
    frames, said = decoded("-map", "0:v:0", "-vf", "scale=8:8", "-pix_fmt", "gray", "-fps_mode", "passthrough", "-f", "rawvideo", "-")
    size, rate = re.search(r"Stream #0.*?: Video: .*?, \d+x(\d+)", said), re.search(r", ([\d.]+) fps", said)
    sound, _ = decoded("-map", "0:a:0", "-ac", "1", "-ar", "8000", "-f", "s16le", "-")
    return {"height": int(size.group(1)) if size else None, "sound": len(sound) / 2 / 8000,
            "picture": len(frames) / tiny / float(rate.group(1)) if rate else 0.0}
