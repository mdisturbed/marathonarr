"""Settings parsing. No Dispatcharr imports."""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

ORDERS = ("episodes", "shuffle")
HEIGHTS = (720, 1080)
ENCODERS = ("auto", "vaapi", "cpu")
STATE_SUBDIR = "state"                     # inside Dispatcharr's data_dir for this plugin
DEFAULT_RENDER_NODE = "/dev/dri/renderD128"


@dataclass(frozen=True)
class ChannelSpec:
    key: str                               # stable id used in URLs and state
    name: str                              # display name
    source: str                            # "folder" in version one
    target: str                            # the folder path for the folder source
    pinned_number: int | None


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
    """One channel per line: 'Name = /folder', 'Name = /folder = 3105' or just '/folder'."""
    specs, errs, seen_keys = [], [], set()
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        name, target, number = _split_line(line)
        source = "folder"
        if target.lower().startswith("folder:"):
            target = target[len("folder:"):].strip()
        elif re.match(r"^[a-z][a-z0-9_]*:", target) and not target.startswith("/"):
            errs.append(f"'{line}': unknown source '{target.split(':', 1)[0]}'; "
                        "this version plays folders only")
            continue
        if not target.startswith("/"):
            errs.append(f"'{line}': the folder must be a full path inside the container, "
                        "such as /library/TV/Show")
            continue
        target = target.rstrip("/") or "/"
        if not name:
            name = Path(target).name or target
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
        specs.append(ChannelSpec(k, name, source, target, pinned))
    return specs, errs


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
        group=(str(settings.get("group") or "").strip() or "Marathonarr"),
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
    )
    return cfg, errs
