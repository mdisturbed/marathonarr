"""Local HTTP server that plays a channel from the clock.

Adapted from YouTube Channels 0.3.1 (ytc/playout.py). Single-threaded by design: Dispatcharr
gives a plugin service one thread and asks plugins not to create their own. Each viewer's
socket is handed to a child process, so no video passes through Python:

- When every file on a channel shares one playable format, one ffmpeg joins them as they are
  (the YouTube Channels path).
- Otherwise the runner process plays each item in turn. With direct play (the default) each
  item plays as it is and only a video or audio track in another codec than the channel's is
  converted to match; with "convert" every item is converted to one format, on Intel graphics
  or the processor.
"""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from .encode import can_copy, channel_format, concat_programmes, concat_script, copy_args, item_plan
from .schedule import now_playing, scheduled_programmes
from .state import schedule_from_dict

MAX_ENTRIES = 2000
RUNNER = Path(__file__).resolve().with_name("runner.py")


def loops_for(total_seconds: float, n_items: int) -> int:
    """How many times to repeat the playlist so one tune-in can run for a day."""
    if total_seconds <= 0 or n_items <= 0:
        return 1
    want = math.ceil(86400 / total_seconds) + 1
    return max(1, min(want, MAX_ENTRIES // n_items))


def python_exe() -> str:
    """A Python interpreter for the runner. Inside a server process sys.executable can be the
    server binary rather than Python, so fall back to python3 on the PATH."""
    exe = sys.executable or ""
    if os.path.basename(exe).startswith("python") and os.access(exe, os.X_OK):
        return exe
    return shutil.which("python3") or shutil.which("python") or "python3"


def runner_plan(items, index: int, offset: float, *, height: int, encoder: str, render_node: str,
                user_agent: str, loops: int, fmt=None, head_start: float = 0.0) -> dict:
    live = [(i, it) for i, it in enumerate(items) if it.duration and it.duration > 0]
    start = next((n for n, (i, _) in enumerate(live) if i == index), 0)
    order = [it for _, it in live[start:] + live[:start]]
    segs = [{"src": it.path, "is_url": it.kind == "url", "duration": it.duration,
             "has_audio": it.has_audio, "offset": offset if n == 0 else 0.0}
            for n, it in enumerate(order)]
    if fmt:
        for seg, it in zip(segs, order):
            seg["direct"] = item_plan(it, fmt)
    return {"segments": segs, "loops": loops, "height": height, "encoder": encoder,
            "render_node": render_node, "user_agent": user_agent, "head_start": head_start}


def programmes_plan(progs, now: float, *, height: int, encoder: str, render_node: str,
                    user_agent: str, fmt=None, head_start: float = 0.0) -> dict:
    """Runner plan for a programme list [(start, end, item)], joined in at now."""
    segs = []
    for n, (start, end, it) in enumerate(progs):
        offset = max(0.0, now - start) if n == 0 else 0.0
        segs.append({"src": it.path, "is_url": it.kind == "url", "duration": it.duration,
                     "has_audio": it.has_audio, "offset": offset, "length": max(0.1, end - start - offset)})
        if fmt:
            segs[-1]["direct"] = item_plan(it, fmt)
    return {"segments": segs, "loops": 1, "height": height, "encoder": encoder,
            "render_node": render_node, "user_agent": user_agent, "head_start": head_start}


def direct_format(items, settings: dict):
    """The channel's format for direct play, or None to convert every item."""
    if settings.get("playback", "direct") != "direct":
        return None
    return channel_format(items)


def upcoming(state, cs, settings: dict, now: float, hours: float = 24.0):
    """What a scheduled channel plays from now: [(start, end, Item)], at most 2000 programmes."""
    blocks, default = schedule_from_dict(cs.schedule)
    pools = {}
    for key in {b.pool for b in blocks} | {default}:
        if state.has(key):
            p = state.channel(key)
            pools[key] = (p.items, p.anchor)
    progs = scheduled_programmes(blocks, default, pools, settings.get("time_zone", ""),
                                 settings.get("day_start", 300), now, now + hours * 3600)
    return progs[:MAX_ENTRIES]


STREAM_HEADERS = (b"HTTP/1.0 200 OK\r\nContent-Type: video/mp2t\r\n"
                  b"Cache-Control: no-store\r\nConnection: close\r\n\r\n")


class _Server(HTTPServer):
    allow_reuse_address = True

    def __init__(self, *a, **kw):
        self.handed_off = set()
        super().__init__(*a, **kw)

    def shutdown_request(self, request):
        if id(request) in self.handed_off:          # the child process owns the connection now
            self.handed_off.discard(id(request))
            request.close()
        else:
            super().shutdown_request(request)

    def handle_error(self, request, client_address):   # a rude client must not spam the log
        pass


class PlayoutServer:
    def __init__(self, state_loader, settings_loader, port: int, work_dir, clock=time.time,
                 log=None, popen=subprocess.Popen):
        """state_loader() -> State; settings_loader() -> dict with height, encoder,
        render_node, copy_when_matching and user_agent."""
        self._state_loader, self._settings_loader = state_loader, settings_loader
        self._clock, self._popen = clock, popen
        self._want_port = port
        self.work_dir = Path(work_dir)
        self._log = log or (lambda msg: None)
        self._procs: list = []                       # (channel key, Popen, plan path)
        self._lock = threading.Lock()
        self._httpd = None
        self.port = None
        self.address = None

    def bind(self, retries: int = 5, wait: float = 1.0) -> None:
        """Open the listening socket. Retries because a previous leader may still be closing."""
        self.work_dir.mkdir(parents=True, exist_ok=True)
        for stale in list(self.work_dir.glob("*.ffconcat")) + list(self.work_dir.glob("*.plan.json")):
            stale.unlink(missing_ok=True)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.0"
            timeout = 10                             # a silent client cannot block the loop

            def log_message(self, *args):
                pass

            def _text(self, code: int, body: str):
                data = body.encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(data)

            def do_HEAD(self):
                self.do_GET()

            def do_GET(self):
                path = self.path.split("?", 1)[0].rstrip("/")
                if path == "/health":
                    return self._text(200, "ok")
                if not path.startswith("/ch/"):
                    return self._text(404, "not found")
                outer._serve(self, path[len("/ch/"):].lower())

        last = None
        for _ in range(max(1, retries)):
            try:
                self._httpd = _Server(("127.0.0.1", self._want_port), Handler)
                break
            except OSError as exc:
                last = exc
                time.sleep(wait)
        else:
            raise last
        self.address = self._httpd.server_address
        self.port = self.address[1]

    def serve_until(self, stop_event, tick=None, poll: float = 1.0) -> None:
        """Accept viewers until stop_event is set. tick() runs about once per poll."""
        self._httpd.timeout = poll
        while not stop_event.is_set():
            try:
                self._httpd.handle_request()
            except Exception as exc:
                self._log(f"playout: {exc}")
            self._reap()
            if tick is not None:
                tick()

    def close(self) -> None:
        with self._lock:
            procs, self._procs = self._procs, []
        for _, proc, plan in procs:
            try:
                proc.terminate()                     # the runner stops its own ffmpeg
                try:
                    proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=5)
            except Exception:
                pass
            Path(plan).unlink(missing_ok=True)
        if self._httpd is not None:
            self._httpd.server_close()
            self._httpd = None

    def _reap(self) -> None:
        with self._lock:
            live = []
            for entry in self._procs:
                if entry[1].poll() is None:
                    live.append(entry)
                else:
                    Path(entry[2]).unlink(missing_ok=True)
            self._procs = live

    def active(self) -> dict:
        self._reap()
        out: dict = {}
        with self._lock:
            for chan_key, _, _ in self._procs:
                out[chan_key] = out.get(chan_key, 0) + 1
        return out

    @staticmethod
    def _present(it) -> bool:
        return it.kind == "url" or os.path.isfile(it.path)

    def command_for(self, cs, settings: dict, now: float, state=None):
        """(argv, plan file text, plan suffix) for a viewer tuning in now, or (None, message)."""
        if cs.source == "schedule":
            return self._scheduled(cs, settings, now, state)
        cur = now_playing(cs.items, cs.anchor, now)
        if cur is None:
            return None, "nothing to play on this channel yet; press Refresh"
        present = [it for it in cs.items if self._present(it)]
        if cs.items[cur[0]] not in present:
            return None, f"file missing: {cs.items[cur[0]].path}"
        idx = present.index(cs.items[cur[0]])
        total = sum(it.duration for it in present if it.duration > 0)
        loops = loops_for(total, len(present))
        if settings.get("copy_when_matching", True) and can_copy(present):
            return ["copy", concat_script(present, idx, cur[1], loops), ".ffconcat"], None
        plan = runner_plan(present, idx, cur[1], height=settings["height"],
                           encoder=settings.get("encoder", "cpu"),
                           render_node=settings.get("render_node", "/dev/dri/renderD128"),
                           user_agent=settings.get("user_agent", "Telecastarr"), loops=loops,
                           fmt=direct_format(present, settings),
                           head_start=settings.get("head_start", 0))
        return ["convert", json.dumps(plan), ".plan.json"], None

    def _scheduled(self, cs, settings, now, state):
        progs = [p for p in upcoming(state, cs, settings, now) if self._present(p[2])]
        if not progs or progs[0][0] > now + 1:
            return None, "nothing to play on this channel yet; press Refresh"
        items = [p[2] for p in progs]
        if settings.get("copy_when_matching", True) and can_copy(items):
            return ["copy", concat_programmes(progs, now), ".ffconcat"], None
        plan = programmes_plan(progs, now, height=settings["height"],
                               encoder=settings.get("encoder", "cpu"),
                               render_node=settings.get("render_node", "/dev/dri/renderD128"),
                               user_agent=settings.get("user_agent", "Telecastarr"),
                               fmt=direct_format(items, settings),
                               head_start=settings.get("head_start", 0))
        return ["convert", json.dumps(plan), ".plan.json"], None

    def _serve(self, handler, chan_key: str) -> None:
        try:
            state = self._state_loader()
            settings = self._settings_loader()
        except Exception as exc:                       # state unreadable: say so, do not hang
            return handler._text(503, f"library unavailable: {exc}")
        if not state.has(chan_key):
            return handler._text(404, "unknown channel")
        cs = state.channel(chan_key)
        if cs.hidden or cs.off_until:
            return handler._text(404, "this channel is not on the air")
        chosen, problem = self.command_for(cs, settings, self._clock(), state)
        if chosen is None:
            return handler._text(503, problem)
        if handler.command == "HEAD":
            handler.send_response(200)
            handler.send_header("Content-Type", "video/mp2t")
            handler.end_headers()
            return
        mode, text, suffix = chosen
        plan = self.work_dir / f"{chan_key}-{uuid.uuid4().hex}{suffix}"
        try:
            with open(plan, "w", encoding="utf-8") as fh:
                fh.write(text)
            argv = copy_args(str(plan), settings.get("head_start", 0)) if mode == "copy" else [python_exe(), str(RUNNER), str(plan)]
            handler.wfile.write(STREAM_HEADERS)
            handler.wfile.flush()
            sock = handler.connection
            sock.settimeout(None)
            os.set_blocking(sock.fileno(), True)       # ffmpeg needs a blocking socket
            proc = self._popen(argv, stdout=sock.fileno(), stderr=subprocess.DEVNULL,
                               stdin=subprocess.DEVNULL)
        except OSError as exc:
            plan.unlink(missing_ok=True)
            self._log(f"playout {chan_key}: {exc}")
            return
        handler.server.handed_off.add(id(handler.request))
        with self._lock:
            self._procs.append((chan_key, proc, str(plan)))
