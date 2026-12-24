"""The plugin's state file: each channel's items, anchor and Dispatcharr records.

Adapted from YouTube Channels 0.3.1 (ytc/library.py and the Store in ytc/service.py). Nothing
is downloaded, so there are no stored videos to trim; items point at the user's own files.
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .schedule import Item, now_playing, reanchor


class StateError(Exception):
    pass


@dataclass
class ChannelState:
    key: str
    name: str = ""
    source: str = "folder"
    target: str = ""
    items: list = field(default_factory=list)
    anchor: float = 0.0
    last_scan: float | None = None
    last_error: str | None = None
    skipped: int = 0                     # files found but not playable at the last scan
    dispatcharr: dict = field(default_factory=dict)
    schedule: dict = field(default_factory=dict)   # scheduled channels: blocks and default pool
    hidden: bool = False                 # a pool only: no Dispatcharr channel
    off_until: str | None = None         # a dated channel off the air: the day it returns
    logo: dict = field(default_factory=dict)       # {"url", "note", "for", "checked"}

    def total_seconds(self) -> float:
        return sum(i.duration for i in self.items if i.duration and i.duration > 0)


def schedule_to_dict(sched) -> dict:
    return {"blocks": [{"days": sorted(b.days), "start": b.start, "end": b.end, "pool": b.pool}
                       for b in sched.blocks], "default": sched.default}


def schedule_from_dict(d: dict):
    from .rules import Block
    blocks = tuple(Block(frozenset(b["days"]), int(b["start"]), int(b["end"]), b["pool"])
                   for b in d.get("blocks") or [])
    return blocks, d.get("default", "")


class State:
    def __init__(self, state_path):
        self.state_path = Path(state_path)
        self.enabled = False
        self.encoder = ""                 # what playback uses: "vaapi" or "cpu"
        self.encoder_note = ""
        self._channels: dict = {}

    def load(self) -> None:
        if not self.state_path.exists():
            return
        try:
            with open(self.state_path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            channels = {}
            for k, c in data.get("channels", {}).items():
                channels[k] = ChannelState(
                    key=c["key"], name=c.get("name", ""), source=c.get("source", "folder"),
                    target=c.get("target", ""), items=[Item(**i) for i in c.get("items", [])],
                    anchor=float(c.get("anchor", 0.0)), last_scan=c.get("last_scan"),
                    last_error=c.get("last_error"), skipped=int(c.get("skipped", 0)),
                    dispatcharr=dict(c.get("dispatcharr", {})),
                    schedule=dict(c.get("schedule") or {}), hidden=bool(c.get("hidden", False)),
                    off_until=c.get("off_until"), logo=dict(c.get("logo") or {}))
        except (ValueError, KeyError, TypeError, AttributeError) as exc:
            raise StateError(f"state file {self.state_path} is damaged: {exc}") from exc
        self._channels = channels
        self.enabled = bool(data.get("enabled", False))
        self.encoder = str(data.get("encoder") or "")
        self.encoder_note = str(data.get("encoder_note") or "")

    def save(self) -> None:
        data = {"version": 1, "enabled": self.enabled, "encoder": self.encoder,
                "encoder_note": self.encoder_note,
                "channels": {k: asdict(c) for k, c in self._channels.items()}}
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_name(self.state_path.name + ".saving")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(data, fh, indent=1)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.state_path)

    def channel(self, key: str) -> ChannelState:
        if key not in self._channels:
            self._channels[key] = ChannelState(key=key)
        return self._channels[key]

    def has(self, key: str) -> bool:
        return key in self._channels

    def keys(self) -> list:
        return list(self._channels)

    def channels(self) -> list:
        return list(self._channels.values())

    def remove_channel(self, key: str) -> None:
        self._channels.pop(key, None)


class Store:
    """The state file, with a cross-process lock for changes."""

    def __init__(self, state_dir):
        self.dir = Path(state_dir)
        self.state_path = self.dir / "state.json"
        self.lock_path = self.dir / ".state.lock"

    def read(self) -> State:
        st = State(self.state_path)
        st.load()
        return st

    @contextlib.contextmanager
    def txn(self):
        self.dir.mkdir(parents=True, exist_ok=True)
        with open(self.lock_path, "a+") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            try:
                st = self.read()
                yield st
                st.save()
            finally:
                fcntl.flock(lock, fcntl.LOCK_UN)


def replace_items(cs: ChannelState, new_items: list, now: float) -> None:
    """Swap in a rescanned item list, keeping what is on air at the same point if it is still
    there. If it was removed, the channel starts the new list from now."""
    cur = now_playing(cs.items, cs.anchor, now)
    cur_id, off = (cs.items[cur[0]].video_id, cur[1]) if cur else (None, 0.0)
    cs.items = list(new_items)
    if cur_id and any(i.video_id == cur_id for i in cs.items):
        new = next(i for i in cs.items if i.video_id == cur_id)
        off = min(off, max(0.0, new.duration - 0.001))
        cs.anchor = reanchor(cs.items, cur_id, off, now)
    else:
        cs.anchor = now
