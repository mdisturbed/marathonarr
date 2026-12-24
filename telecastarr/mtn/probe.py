"""Run times and formats from ffprobe, cached so each file is measured once."""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

USER_AGENT = "Telecastarr"           # the version is added by the caller
FILE_TIMEOUT = 60
URL_TIMEOUT = 90


@dataclass(frozen=True)
class Probe:
    duration: float
    vcodec: str = ""
    width: int = 0
    height: int = 0
    pix_fmt: str = ""
    acodec: str = ""
    sample_rate: int = 0
    channels: int = 0

    @property
    def has_audio(self) -> bool:
        return bool(self.acodec)

    @property
    def sig(self) -> str:
        """Equal signatures mean the files can be joined without converting."""
        return f"{self.vcodec}|{self.width}x{self.height}|{self.pix_fmt}|{self.acodec}|{self.sample_rate}|{self.channels}"


class ProbeError(Exception):
    pass


def probe_args(target: str, is_url: bool, user_agent: str = USER_AGENT) -> list:
    args = ["ffprobe", "-v", "error", "-hide_banner"]
    if is_url:
        args += ["-user_agent", user_agent, "-rw_timeout", str(30 * 1000000)]
    args += ["-show_entries",
             "format=duration:stream=codec_type,codec_name,width,height,pix_fmt,sample_rate,channels",
             "-of", "json", target]
    return args


def parse_probe(text: str) -> Probe:
    try:
        data = json.loads(text or "{}")
    except ValueError as exc:
        raise ProbeError("ffprobe gave an unreadable answer") from exc
    try:
        duration = float((data.get("format") or {}).get("duration") or 0)
    except (TypeError, ValueError):
        duration = 0.0
    if duration <= 0:
        raise ProbeError("no run time (the file may be damaged or still copying)")
    v = next((s for s in data.get("streams") or [] if s.get("codec_type") == "video"
              and s.get("codec_name") not in ("mjpeg", "png", "bmp")), None)
    if v is None:
        raise ProbeError("no video stream")
    a = next((s for s in data.get("streams") or [] if s.get("codec_type") == "audio"), None)

    def num(d, k):
        try:
            return int(float((d or {}).get(k) or 0))
        except (TypeError, ValueError):
            return 0
    return Probe(duration=duration, vcodec=str(v.get("codec_name") or ""), width=num(v, "width"),
                 height=num(v, "height"), pix_fmt=str(v.get("pix_fmt") or ""),
                 acodec=str((a or {}).get("codec_name") or ""), sample_rate=num(a, "sample_rate"),
                 channels=num(a, "channels"))


class ProbeCache:
    """path -> probe result, keyed on what would change if the file changed."""

    def __init__(self, path, run=subprocess.run, user_agent: str = USER_AGENT):
        self.path = Path(path)
        self._run = run
        self.user_agent = user_agent
        self._data: dict = {}
        self._dirty = False
        self.measured = 0
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict) and raw.get("version") == 1:
                self._data = dict(raw.get("entries") or {})
        except (OSError, ValueError):
            self._data = {}

    @staticmethod
    def _stamp(source_file: str, target: str) -> str:
        if source_file == target and re.match(r"https?://", target, re.I):
            return "web"                       # a public domain video: its address is its name
        try:
            st = os.stat(source_file)
        except OSError:
            return ""
        return f"{st.st_size}:{int(st.st_mtime)}:{target}"

    def get(self, source_file: str, target: str, is_url: bool) -> Probe:
        stamp = self._stamp(source_file, target)
        hit = self._data.get(source_file)
        if hit and hit.get("stamp") == stamp and stamp:
            if hit.get("error"):
                raise ProbeError(hit["error"])
            return Probe(**hit["probe"])
        self.measured += 1
        try:
            res = self._run(probe_args(target, is_url, self.user_agent), capture_output=True,
                            text=True, timeout=URL_TIMEOUT if is_url else FILE_TIMEOUT)
        except FileNotFoundError as exc:
            raise ProbeError("ffprobe is not installed in this container") from exc
        except subprocess.TimeoutExpired as exc:
            raise ProbeError("ffprobe timed out") from exc   # not cached: try again next time
        if res.returncode != 0:
            err = (res.stderr or "").strip().splitlines()
            msg = (err[-1] if err else f"ffprobe exit code {res.returncode}")[:200]
            if not is_url:                                  # an address may work later
                self._data[source_file] = {"stamp": stamp, "error": msg}
                self._dirty = True
            raise ProbeError(msg)
        try:
            pr = parse_probe(res.stdout)
        except ProbeError as exc:
            self._data[source_file] = {"stamp": stamp, "error": str(exc)}
            self._dirty = True
            raise
        self._data[source_file] = {"stamp": stamp, "probe": asdict(pr)}
        self._dirty = True
        return pr

    def forget_missing(self, keep: set) -> None:
        for k in [k for k in self._data if k not in keep]:
            del self._data[k]
            self._dirty = True

    def save(self) -> None:
        if not self._dirty:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".saving")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "entries": self._data}, fh)
        os.replace(tmp, self.path)
        self._dirty = False
