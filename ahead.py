"""Reading a stream ahead for ffmpeg. YouTube's nearest server doesn't hold every stretch of a video: one it has to
pull in first arrives at some 0.1 MB/s, always the same stretch however often it is asked for, and ffmpeg, which reads
one piece at a time, waited about 20 seconds for each. So ffmpeg reads from this small server on 127.0.0.1, which
fetches several pieces at once and gets the rest of a crawling one from the second server YouTube's own address
names. Only what is just ahead of the reader is fetched. Streams that need a cookie also come through here (Relay):
ffmpeg would have to be given it on its command line, which other programs on the PC can read. No window code."""
from __future__ import annotations

import http.server
import re
import threading
import time
import uuid
from collections import deque
from typing import Callable, Optional
from urllib.parse import parse_qs, urljoin, urlsplit

PIECES = 6  # fetched at once
PIECE_SECONDS = 0.8  # of the stream in one piece, so little is fetched in vain after the end of a part
SMALLEST, LARGEST = 128 * 1024, 1024 * 1024
FIRST = 64 * 1024  # the first piece after every jump: ffmpeg often only looks at the start and jumps on
TRIES = 5
GIVE_UP = 75  # seconds for one piece; ffmpeg itself waits 120
RESCUES = 3  # pieces asked for a second time at once


def second_address(url: str) -> Optional[str]:
    """The same stream on the other server a YouTube address names (mn=first,second), or None."""
    u = urlsplit(url)
    q = parse_qs(u.query)
    names, n = (q.get("mn") or [""])[0].split(","), (q.get("fvip") or [""])[0]
    if u.scheme != "https" or not (u.hostname or "").endswith(".googlevideo.com") or len(names) < 2 or not n.isdigit() \
            or not re.fullmatch(r"sn-[a-z0-9-]+", names[1]):
        return None
    return u._replace(netloc=f"rr{n}---{names[1]}.googlevideo.com").geturl()


def _status(e: Exception) -> int:
    """The HTTP status of a failed request, 502 for a lost connection."""
    if hasattr(e, "close"):  # yt-dlp's HTTPError still holds the connection
        e.close()
    return getattr(e, "status", None) or 502


class Refused(Exception):
    def __init__(self, status: int = 502):
        super().__init__(f"HTTP {status}")
        self.status = status


class _Piece:
    """Bytes a..b of a stream, being fetched. Ends with `data` or `failed`, or is dropped (`over` set)."""

    def __init__(self, stream: "Stream", a: int, b: int):
        self.s, self.a, self.b = stream, a, b
        self.data: Optional[bytes] = None
        self.failed = 0  # the HTTP status
        self.over, self.trouble = threading.Event(), threading.Event()
        self.buf = bytearray()  # what the first server sent so far
        self.helper = threading.Thread(target=self._rescue, daemon=True) if stream.second else None
        if self.helper:
            self.helper.start()
        threading.Thread(target=self._main, daemon=True).start()

    def _fetch(self, url: str, a: int, buf: bytearray) -> None:
        """Add the bytes from `a` to the end of the piece to `buf`."""
        r = self.s.open_url(url, {**self.s.headers, "Range": f"bytes={a}-{self.b}"})
        try:
            if r.status != 206:
                raise Refused(r.status if r.status >= 400 else 502)
            m = re.match(r"bytes (\d+)-(\d+)/(\d+)$", r.headers.get("Content-Range") or "")
            if not m or int(m.group(1)) != a or self.s.size not in (None, int(m.group(3))) \
                    or int(m.group(2)) != min(self.b, int(m.group(3)) - 1):
                raise Refused()  # not the bytes that were asked for
            self.s.size = int(m.group(3))
            self.b = min(self.b, self.s.size - 1)
            while a <= self.b and not self.over.is_set():
                d = r.read(min(32768, self.b + 1 - a))
                if not d:
                    raise Refused()
                buf += d
                a += len(d)
        finally:
            r.close()

    def _finish(self, data: bytes) -> None:
        with self.s.lock:
            if not self.over.is_set():
                self.data = data
                self.over.set()

    def _main(self) -> None:
        begun, status = time.monotonic(), 502
        for n in range(TRIES):
            t0 = time.monotonic()
            try:
                self._fetch(self.s.url, self.a + len(self.buf), self.buf)
                if n == 0 and not self.over.is_set():
                    self.s.rates.append(len(self.buf) / max(0.05, time.monotonic() - t0))
                return self._finish(bytes(self.buf))
            except Exception as e:  # noqa: BLE001 - the site or the connection: try again
                status = _status(e)
            self.trouble.set()
            if 400 <= status < 500 and n or time.monotonic() - begun > GIVE_UP - 30:
                break
            if self.over.wait(2 ** n / 2):
                return
        if self.helper:
            self.helper.join(max(1.0, GIVE_UP - (time.monotonic() - begun)))  # it may still get the piece
        with self.s.lock:
            if not self.over.is_set():
                self.failed = status
                self.over.set()

    def _rescue(self) -> None:
        """When this piece crawls while others didn't, or fails: the rest of it from the second server. (On a slow
        line every piece is about as slow as the others, and nothing is asked for twice.)"""
        t0 = time.monotonic()
        while not self.trouble.is_set():
            if self.over.wait(0.2):
                return
            spent = time.monotonic() - t0
            best = max(self.s.rates, default=0.0)  # of the last few pieces: a line can get slower
            if spent > 1 and len(self.buf) / spent < best / (2 * PIECES) or spent > 4 and not (self.buf or best):
                break
        with self.s.rescues:
            if self.over.is_set():
                return
            head, rest, t0 = bytes(self.buf), bytearray(), time.monotonic()
            try:
                self._fetch(self.s.second, self.a + len(head), rest)
                if not self.over.is_set():
                    self.s.rates.append(len(rest) / max(0.05, time.monotonic() - t0))
                self._finish(head + rest)
            except Exception as e:  # noqa: BLE001 - the first server is still at it
                _status(e)


class Stream:
    def __init__(self, url: str, headers: dict, open_url: Callable, rate: float = 0, second: Optional[str] = None):
        """`open_url(url, headers)` gives an answer with status, headers, read(n) and close(); `rate` in kbit/s."""
        self.url, self.second, self.headers, self.open_url = url, second, dict(headers or {}), open_url
        self.piece = int(min(LARGEST, max(SMALLEST, (rate or 3000) * 125 * PIECE_SECONDS)))
        self.size: Optional[int] = None
        self.rates: deque = deque(maxlen=PIECES)  # bytes per second of the last pieces
        self.broken = 0  # the HTTP status that broke off an answer halfway
        self.lock, self.rescues = threading.Lock(), threading.Semaphore(RESCUES)
        self.closed = False
        self._coming: deque = deque()  # the pieces of the answer being given

    def drop(self) -> None:
        """Stop fetching for the answer being given."""
        for p in list(self._coming):
            p.over.set()

    def close(self) -> None:
        self.closed = True
        self.drop()

    def answer(self, h: http.server.BaseHTTPRequestHandler) -> None:
        m = re.match(r"bytes=(\d+)-(\d*)$", h.headers.get("Range") or "bytes=0-")
        if not m:
            return h.send_error(416)
        at, last = int(m.group(1)), int(m.group(2)) if m.group(2) else None
        if self.size is not None and at >= self.size:
            return h.send_error(416)
        self.drop()  # ffmpeg reads in one place at a time: it jumped here, and nobody hears the answer before
        coming = self._coming = deque()
        window, size = 1, FIRST
        try:
            started = False
            while not self.closed and coming is self._coming:
                while len(coming) < window and (self.size is None or at < self.size) and (last is None or at <= last):
                    end = at + size - 1
                    end = end if last is None else min(end, last)
                    coming.append(_Piece(self, at, end if self.size is None else min(end, self.size - 1)))
                    at, size = end + 1, min(self.piece, size * 4)
                if not coming:
                    return
                p = coming[0]
                p.over.wait()
                if p.data is None:
                    if p.failed and started:  # all that is left is to break the answer off
                        self.broken = p.failed
                    return None if started else h.send_error(p.failed or 502)
                coming.popleft()
                if not started:
                    total = self.size or p.b + 1
                    end = total - 1 if last is None else min(last, total - 1)
                    h.send_response(206)
                    h.send_header("Content-Type", "application/octet-stream")
                    h.send_header("Accept-Ranges", "bytes")
                    h.send_header("Content-Range", f"bytes {p.a}-{end}/{total}")
                    h.send_header("Content-Length", str(end + 1 - p.a))
                    h.end_headers()
                    started = True
                h.wfile.write(p.data)
                window = min(PIECES, window * 2)  # it is really reading here, not only looking
        except OSError:
            pass  # ffmpeg has what it wants, or jumps to another place
        finally:
            for p in coming:
                p.over.set()


SECRET = ("cookie", "authorization")  # headers that carry a sign-in


class Relay:
    """Passes one address on as it is, asked for with open_url, which knows the cookies. In an HLS playlist every
    address is replaced by one of this server, so that its pieces come the same way."""

    def __init__(self, server: "Server", url: str, headers: Optional[dict], open_url: Callable,
                 span: Optional[tuple] = None):
        self.span = span  # a piece of an HLS stream: from when to when it is
        self.server, self.url, self.open_url = server, url, open_url
        self.headers = {**(headers or {}), "Accept-Encoding": "identity"}
        self.closed = False
        self.broken = 0  # the site's answer broke off, and nobody asked for the rest since: its status, or 502
        self._broke_at = 0

    def close(self) -> None:
        self.closed = True

    def _open(self, headers: dict):
        for n in range(4):
            try:
                return self.open_url(self.url, headers)
            except Exception as e:  # noqa: BLE001 - the site or the connection
                status = _status(e)
                if status < 500 or n == 3 or self.closed:
                    raise Refused(status) from None
                time.sleep(2 ** n)

    def answer(self, h: http.server.BaseHTTPRequestHandler) -> None:
        asked = h.headers.get("Range")
        m = re.match(r"bytes=(\d+)", asked or "")
        at = int(m.group(1)) if m else 0
        try:
            r = self._open({**self.headers, **({"Range": asked} if asked else {})})
        except Refused as e:
            self.broken, self._broke_at = e.status, at
            return h.send_error(e.status)
        if at <= self._broke_at:  # ffmpeg goes on where it broke off
            self.broken = 0

        def read() -> bytes:
            nonlocal left, at
            try:
                got = r.read(65536)
            except Exception as e:  # noqa: BLE001
                self.broken, self._broke_at = _status(e), at
                raise
            left -= len(got)
            at += len(got)
            if not got and left > 0:  # it ended early without saying so
                self.broken, self._broke_at = 502, at
            return got
        size = r.headers.get("Content-Length") or ""
        left = int(size) if size.isdigit() else 0
        try:
            data = read()
            if data.lstrip(b"\xef\xbb\xbf").startswith(b"#EXTM3U"):
                while more := read():
                    data += more
                text = self._playlist(data.decode("utf-8-sig", "replace"), getattr(r, "url", None) or self.url)
                return self._send(h, 200, {"Content-Type": "application/vnd.apple.mpegurl"}, text.encode())
            keep = ("Content-Type", "Content-Length", "Content-Range", "Accept-Ranges")
            self._send(h, r.status, {k: r.headers.get(k) for k in keep if r.headers.get(k)}, data, whole=False)
            while data and not self.closed:
                data = read()
                h.wfile.write(data)
        except Exception:  # noqa: BLE001 - ffmpeg hung up, or the site did: ffmpeg sees that bytes are missing
            pass
        finally:
            r.close()

    @staticmethod
    def _send(h, status: int, headers: dict, data: bytes, whole: bool = True) -> None:
        h.send_response(status)
        for k, v in {**headers, **({"Content-Length": len(data)} if whole else {}), "Connection": "close"}.items():
            h.send_header(k, str(v))
        h.end_headers()
        h.wfile.write(data)

    def _playlist(self, text: str, base: str) -> str:
        def local(address: str, span: Optional[tuple] = None) -> str:
            url = urljoin(base, address)
            if not re.match(r"https?://", url, re.I):
                return address
            # A sign-in is for the site it was given for. (open_url adds the cookies meant for the other one.)
            headers = self.headers if urlsplit(url)[:2] == urlsplit(self.url)[:2] else {
                k: v for k, v in self.headers.items() if k.lower() not in SECRET}
            return self.server.relay(url, headers, self.open_url, span)
        out, at, long = [], 0.0, None  # when the next piece starts, and its length once #EXTINF gave it
        for line in map(str.strip, text.splitlines()):
            if line.startswith("#"):
                m = re.match(r"#EXTINF:\s*([\d.]+)", line)
                long = float(m.group(1)) if m else long
                line = re.sub(r'URI="([^"]+)"', lambda m: f'URI="{local(m.group(1))}"', line)
            elif line:
                line = local(line, None if long is None else (at, at + long))
                at, long = at + (long or 0.0), None
            out.append(line)
        return "\n".join(out) + "\n"


class Server:
    """Gives ffmpeg a local address for each stream, until close()."""

    def __init__(self):
        streams = self._streams = {}
        self._relays: dict = {}  # address -> its local address

        class H(http.server.BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"
            timeout = 10  # for the question; the answer takes as long as ffmpeg needs

            def log_message(self, *a):
                pass

            def do_GET(self):
                self.close_connection = True
                self.connection.settimeout(None)
                s = streams.get(self.path)
                if s is None:
                    return self.send_error(404)
                s.answer(self)

        self._http = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self._http.daemon_threads = True
        self._http.handle_error = lambda *a: None
        threading.Thread(target=self._http.serve_forever, kwargs={"poll_interval": 0.1}, daemon=True).start()

    def broken(self, until: float = float("inf")) -> int:
        """Whether ffmpeg missed something since the last time this was asked, because an answer broke off or was
        refused: the site's status, or 0. Pieces that only start at `until` (seconds) don't count: ffmpeg reads a
        little more than it needs."""
        found = 0
        for s in list(self._streams.values()):
            span = getattr(s, "span", None)
            if not span or span[0] < until:
                found = found or s.broken
            s.broken = 0
        return found

    def relay(self, url: str, headers: Optional[dict], open_url: Callable, span: Optional[tuple] = None) -> str:
        """A local address for one that needs cookies."""
        if url not in self._relays:
            # ffmpeg goes by the ending when it reads HLS.
            end = re.search(r"\.[A-Za-z0-9]{1,5}$", urlsplit(url).path)
            self._relays[url] = self.add(Relay(self, url, headers, open_url, span), end.group(0) if end else "")
        return self._relays[url]

    def add(self, stream, ending: str = "") -> str:
        path = f"/{uuid.uuid4().hex}{ending}"  # other programs on this PC can't guess it
        self._streams[path] = stream
        return f"http://127.0.0.1:{self._http.server_port}{path}"

    def close(self) -> None:
        for s in list(self._streams.values()):
            s.close()
        self._http.shutdown()
        self._http.server_close()
