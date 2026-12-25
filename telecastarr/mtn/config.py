"""Settings parsing. No Dispatcharr imports."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

from .rules import MAX_ITEMS, WEB_SOURCES, Rule, RuleError, parse_target

ORDERS = ("episodes", "shuffle")
HEIGHTS = (720, 1080)
ENCODERS = ("auto", "vaapi", "cpu")
PLAYBACKS = ("direct", "convert")
STATE_SUBDIR = "state"                     # inside Dispatcharr's data_dir for this plugin
DEFAULT_RENDER_NODE = "/dev/dri/renderD128"


@dataclass(frozen=True)
class ChannelSpec:
    key: str                               # stable id used in URLs and state
    name: str                              # display name
    source: str                            # "folder", "smart", "schedule" or a public domain source
    target: str                            # the folder path, or a public domain source's search
    pinned_number: int | None
    rule: Rule | None = None

    @property
    def hidden(self) -> bool:
        return bool(self.rule and self.rule.options.hidden)

    @property
    def web(self) -> bool:
        """True for the public domain sources, whose videos play from their own sites."""
        return self.source in WEB_SOURCES.values()

    @property
    def dates(self):
        return self.rule.options.dates if self.rule else None


@dataclass(frozen=True)
class Config:
    channels: list
    group: str
    start_number: int
    order: str
    height: int
    encoder: str
    render_node: str
    copy_when_matching: bool
    play_strm: bool
    check_minutes: int
    state_dir: Path
    port: int
    library_folders: tuple = ()
    time_zone: str = ""
    day_start: int = 300                   # minutes after midnight when a broadcast day begins
    playback: str = "direct"               # "direct": play files as they are; "convert": one format
    channel_logos: bool = True             # look up show logos on TVmaze
    head_start: int = 30                   # seconds sent at once when a channel starts
    web_items: int = 20                    # videos at a time on a public domain channel


def channel_key(name: str) -> str:
    """Stable, URL-safe key for a channel name: lower-case words joined by dashes."""
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:48]
    if not slug:
        slug = "ch-" + hashlib.sha1(name.encode("utf-8")).hexdigest()[:8]
    return slug


def _split_line(line: str):
    """'Name = /folder = 3105' -> (name, folder, number text). Name and number are optional."""
    parts = [p.strip() for p in line.split("=")]
    number = ""
    if len(parts) > 1 and parts[-1].isdigit():
        number = parts.pop()
    if len(parts) == 1:
        return "", parts[0], number
    # A folder may itself contain '=': everything after the first '=' is the folder.
    return parts[0], "=".join(parts[1:]).strip(), number


def parse_channel_lines(text: str):
    """One channel per line: 'Name = target' or 'Name = target = 3105', where target is a
    folder, 'smart: ...' or 'schedule: ...' (see rules.py). A line with only a folder uses
    the folder's name."""
    specs, errs, seen_keys = [], [], set()
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, target, number = _split_line(line)
        try:
            rule = parse_target(target)
        except RuleError as exc:
            errs.append(f"'{line}': {exc}")
            continue
        if not name:
            if rule.source != "folder":
                errs.append(f"'{line}': give the channel a name, as in 'Name = {target}'")
                continue
            name = Path(rule.target).name or rule.target
        pinned = None
        if number:
            if int(number) < 1:
                errs.append(f"'{line}': channel number must be 1 or more")
                continue
            pinned = int(number)
        k = channel_key(name)
        if k in seen_keys:
            errs.append(f"'{line}': a channel named '{name}' is listed more than once")
            continue
        seen_keys.add(k)
        specs.append(ChannelSpec(k, name, rule.source, rule.target, pinned, rule))
    # A schedule's blocks name other channels on the list; check they exist and are not schedules.
    by_key = {s.key: s for s in specs}
    good = []
    for s in specs:
        if s.source == "schedule":
            pools = [(b.pool, b.pool_name) for b in s.rule.schedule.blocks] + \
                    [(s.rule.schedule.default, s.rule.schedule.default_name)]
            bad = [n for k, n in pools if k not in by_key]
            loops = [n for k, n in pools if k in by_key and by_key[k].source == "schedule"]
            if bad or loops:
                why = (f"no channel named {', '.join(sorted(set(bad)))} on the list" if bad else
                       f"{', '.join(sorted(set(loops)))} is itself a schedule")
                errs.append(f"'{s.name}': {why}")
                continue
        good.append(s)
    return good, errs


def _num(settings, name, default, lo, hi, errs):
    raw = settings.get(name, default)
    if raw is None or raw == "":
        return default
    try:
        val = int(float(str(raw).strip()))
    except (TypeError, ValueError):
        errs.append(f"{name}: '{raw}' is not a number; using {default}")
        return default
    if val < lo or val > hi:
        clamped = min(max(val, lo), hi)
        errs.append(f"{name}: {val} is outside {lo} to {hi}; using {clamped}")
        return clamped
    return val


def _bool(raw, default):
    if isinstance(raw, bool):
        return raw
    if raw is None or raw == "":
        return default
    return str(raw).strip().lower() in ("1", "true", "yes", "on")


def _choice(settings, name, default, allowed, errs):
    raw = str(settings.get(name) or default).strip().lower()
    if raw not in allowed:
        errs.append(f"{name}: '{raw}' is not one of {', '.join(allowed)}; using {default}")
        return default
    return raw


def _folders(raw, errs) -> tuple:
    out = []
    for line in str(raw or "").replace(",", "\n").splitlines():
        line = line.strip().rstrip("/")
        if not line:
            continue
        if not line.startswith("/"):
            errs.append(f"library_folders: '{line}' must be a full path inside the container")
            continue
        out.append(line)
    return tuple(dict.fromkeys(out))


def _time_zone(raw, errs) -> str:
    tz = str(raw or "").strip()
    if not tz:
        return ""
    try:
        from zoneinfo import ZoneInfo
        ZoneInfo(tz)
    except Exception:
        errs.append(f"time_zone: '{tz}' is not a time zone name such as America/New_York; using the container's")
        return ""
    return tz


def _day_start(raw, errs) -> int:
    text = str(raw or "").strip() or "05:00"
    try:
        h, _, m = text.partition(":")
        val = int(h) * 60 + int(m or 0)
        if not 0 <= val < 1440:
            raise ValueError
        return val
    except ValueError:
        errs.append(f"day_start: '{text}' is not a time like 05:00; using 05:00")
        return 300


def state_dir_for(data_dir) -> Path:
    if not data_dir:
        raise ValueError("Dispatcharr did not provide a data folder for this plugin")
    return Path(data_dir) / STATE_SUBDIR


def load_config(settings: dict, data_dir):
    settings = settings or {}
    errs: list = []
    channels, ch_errs = parse_channel_lines(str(settings.get("channels") or ""))
    errs.extend(ch_errs)
    height = _num(settings, "height", 1080, 0, 100000, errs)
    if height not in HEIGHTS:
        errs.append(f"height: {height} is not one of {HEIGHTS}; using 1080")
        height = 1080
    cfg = Config(
        channels=channels,
        group=(str(settings.get("group") or "").strip() or "Telecastarr"),
        start_number=_num(settings, "start_number", 3100, 1, 99999, errs),
        order=_choice(settings, "order", "episodes", ORDERS, errs),
        height=height,
        encoder=_choice(settings, "encoder", "auto", ENCODERS, errs),
        render_node=(str(settings.get("render_node") or "").strip() or DEFAULT_RENDER_NODE),
        copy_when_matching=_bool(settings.get("copy_when_matching"), True),
        play_strm=_bool(settings.get("play_strm"), True),
        check_minutes=_num(settings, "check_minutes", 360, 30, 10080, errs),
        state_dir=state_dir_for(data_dir),
        port=_num(settings, "port", 8800, 1024, 65535, errs),
        library_folders=_folders(settings.get("library_folders"), errs),
        time_zone=_time_zone(settings.get("time_zone"), errs),
        day_start=_day_start(settings.get("day_start"), errs),
        playback=_choice(settings, "playback", "direct", PLAYBACKS, errs),
        channel_logos=_bool(settings.get("channel_logos"), True),
        head_start=_num(settings, "head_start", 30, 0, 120, errs),
        web_items=_num(settings, "web_items", 20, 1, MAX_ITEMS, errs),
    )
    return cfg, errs
