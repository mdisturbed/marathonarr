"""Plays a list of items back to back on stdout.

Started by the playout server as its own process, one per viewer, with the viewer's socket
as stdout. It runs one ffmpeg per item; each ffmpeg continues the timestamps of the one
before. An item either plays as it is, with only a part that differs from the channel's
codecs converted (direct play), or is converted whole to the channel's one format. It is a separate process, not a thread,
because Dispatcharr gives a plugin service one thread.

Usage: python runner.py PLAN.json
"""
from __future__ import annotations

import json
import signal
import subprocess
import sys
import time
from pathlib import Path

if __package__ in (None, ""):                       # run as a script by the playout server
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from mtn.encode import convert_args, direct_args    # noqa: E402
else:
    from .encode import convert_args, direct_args

GONE = ("broken pipe", "connection reset by peer")
MAX_FAILURES = 3            # in a row; then stop rather than spin
FAST_FAIL = 8.0             # seconds; a quicker failure on Intel graphics retries on the processor


def viewer_left(code: int, err: str) -> bool:
    """ffmpeg stopped because nobody is reading: killed by SIGPIPE, or it said so."""
    return code == -signal.SIGPIPE or (code != 0 and any(g in err for g in GONE))


class Runner:
    def __init__(self, plan: dict, run_popen=subprocess.Popen, clock=time.monotonic, out=None):
        self.plan = plan
        self._popen, self._clock = run_popen, clock
        self.encoder = plan.get("encoder", "cpu")
        self.out = out
        self.proc = None
        self.stopping = False
        self.played: list = []          # (src, encoder, return code) for tests and the log

    def stop(self, *_):
        self.stopping = True
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()

    def _args(self, seg: dict, ts: float, encoder: str, burst: float = 0.0) -> list:
        if seg.get("direct"):
            return direct_args(seg["src"], is_url=seg.get("is_url", False),
                               offset=seg.get("offset", 0.0), plan=seg["direct"], encoder=encoder,
                               render_node=self.plan.get("render_node", "/dev/dri/renderD128"),
                               ts_offset=ts, user_agent=self.plan.get("user_agent", "Telecastarr"),
                               length=seg.get("length"), burst=burst)
        return convert_args(seg["src"], is_url=seg.get("is_url", False), offset=seg.get("offset", 0.0),
                            height=self.plan["height"], encoder=encoder,
                            render_node=self.plan.get("render_node", "/dev/dri/renderD128"),
                            has_audio=seg.get("has_audio", True), ts_offset=ts,
                            user_agent=self.plan.get("user_agent", "Telecastarr"),
                            length=seg.get("length"), burst=burst)

    def _one(self, seg: dict, ts: float, encoder: str, burst: float = 0.0):
        args = self._args(seg, ts, encoder, burst)
        started = self._clock()
        self.proc = self._popen(args, stdout=self.out, stderr=subprocess.PIPE,
                                stdin=subprocess.DEVNULL)
        _, err = self.proc.communicate()
        code = self.proc.returncode
        self.proc = None
        text = (err or b"").decode("utf-8", "replace").lower() if isinstance(err, bytes) else (err or "").lower()
        self.played.append((seg["src"], encoder, code))
        return code, text, self._clock() - started

    def run(self) -> int:
        segs = self.plan.get("segments") or []
        if not segs:
            return 2
        loops = max(1, int(self.plan.get("loops", 1)))
        ts, failures = 0.0, 0
        # The head start: the first seconds go out at once so Dispatcharr has a buffer, then
        # everything plays at normal speed, staying that far ahead. Spread over the first items
        # when the first is shorter than the head start.
        head = max(0.0, float(self.plan.get("head_start", 0) or 0))
        order = [dict(s) for s in segs]
        for n in range(loops * len(order)):
            if self.stopping:
                return 0
            seg = dict(order[n % len(order)])
            if n >= len(order):
                seg["offset"] = 0.0                 # only the first item starts part-way
            planned = float(seg["length"]) if seg.get("length") else \
                max(0.0, float(seg.get("duration", 0.0)) - float(seg.get("offset", 0.0)))
            burst = min(head, planned) if planned > 0 else head
            code, err, took = self._one(seg, ts, self.encoder, burst)
            if self.stopping or viewer_left(code, err):
                return 0                            # the viewer left
            if code != 0 and self.encoder == "vaapi" and took < FAST_FAIL:
                self.encoder = "cpu"                # Intel graphics could not do it; use the processor
                code, err, took = self._one(seg, ts, "cpu", burst)
                if self.stopping or viewer_left(code, err):
                    return 0
            if code == 0:
                head = max(0.0, head - burst)
            if code == 0:
                failures = 0
                ts += planned
            else:
                failures += 1
                ts += min(took, planned)
                if failures >= MAX_FAILURES or failures >= len(order):
                    return 3
        return 0


def main(argv) -> int:
    if len(argv) != 2:
        print("usage: runner.py PLAN.json", file=sys.stderr)
        return 2
    with open(argv[1], "r", encoding="utf-8") as fh:
        plan = json.load(fh)
    r = Runner(plan, out=sys.stdout.buffer)
    signal.signal(signal.SIGTERM, r.stop)
    signal.signal(signal.SIGINT, r.stop)
    try:
        return r.run()
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
