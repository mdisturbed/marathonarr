"""Clock maths for a looping playlist. Pure functions, no I/O.

Taken from YouTube Channels 0.3.1 (ytc/schedule.py). Item gains the fields a media library
needs (episode numbers, source kind, format signature); the maths is unchanged.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Item:
    video_id: str                  # stable id (from the file's path inside its channel folder)
    title: str                     # show or movie title
    description: str
    duration: float
    path: str                      # file path, or the address read from a .strm file
    sub_title: str = ""            # episode title
    season: int | None = None
    episode: int | None = None
    year: int | None = None
    kind: str = "file"             # "file" or "url"
    sig: str = ""                  # format signature from ffprobe; equal signatures can be joined as is
    has_audio: bool = True


def _playable(items):
    return [(i, it) for i, it in enumerate(items) if it.duration and it.duration > 0]


def now_playing(items, anchor: float, now: float):
    """Return (index into items, seconds into that item), or None if nothing can play."""
    live = _playable(items)
    total = sum(it.duration for _, it in live)
    if not live or total <= 0:
        return None
    pos = (now - anchor) % total
    for idx, it in live:
        if pos < it.duration:
            return idx, float(pos)
        pos -= it.duration
    idx, it = live[-1]          # float rounding at the very end of the loop
    return idx, float(it.duration)


def programmes(items, anchor: float, start: float, end: float):
    """Programmes (start, end, item) covering [start, end); the first may begin before start."""
    cur = now_playing(items, anchor, start)
    if cur is None or end <= start:
        return []
    live = _playable(items)
    order = [idx for idx, _ in live]
    k = order.index(cur[0])
    t = start - cur[1]
    out = []
    while t < end:
        it = live[k][1]
        out.append((t, t + it.duration, it))
        t += it.duration
        k = (k + 1) % len(live)
    return out


def reanchor(items_new, current_id: str, offset: float, now: float) -> float:
    """Anchor for a changed playlist so that current_id is still playing at the same offset."""
    before = 0.0
    for it in items_new:
        if it.video_id == current_id:
            return now - (before + offset)
        if it.duration and it.duration > 0:
            before += it.duration
    return now


# -- broadcast days (time-of-day blocks) -------------------------------------------------------
#
# A scheduled channel lays out each broadcast day (by default 05:00 to 05:00 local time) from
# blocks such as "Sat 07:00-12:00 Cartoons". Each block plays whole items from its pool,
# starting with the item the pool's own loop reaches next at that moment, so a pool used on
# several days moves on rather than repeating itself. An item that runs past its block's end
# finishes, and the next block starts late; only the last item of a broadcast day is cut at the
# day's end. Every day is worked out from its own start, so any two callers agree.

def _local_tz(name: str):
    import os
    from datetime import datetime
    from zoneinfo import ZoneInfo
    for candidate in (name, os.environ.get("TZ", "")):
        if candidate:
            try:
                return ZoneInfo(candidate)
            except Exception:
                pass
    return datetime.now().astimezone().tzinfo


def _wall(day, minutes: int, tz) -> float:
    from datetime import datetime, time, timedelta
    return (datetime.combine(day, time(0)) + timedelta(minutes=minutes)).replace(tzinfo=tz).timestamp()


def day_segments(blocks, default: str, weekday: int, day_start: int):
    """(start minute, end minute, pool) runs covering one broadcast day, minutes counted from the
    day's start. An earlier block wins where two overlap; time in no block plays the default.

    A block's days are calendar days: "Sat 01:00-03:00" is early Saturday morning, which falls in
    Friday's broadcast day when the day starts at 05:00."""
    slots = [default] * 1440
    for b in reversed(blocks):                   # reversed: the first listed block is written last
        calendar_day = weekday if b.start >= day_start else (weekday + 1) % 7
        if calendar_day not in b.days:
            continue
        s = (b.start - day_start) % 1440
        e = (b.end - day_start) % 1440 or 1440
        if e <= s:
            e = 1440                             # runs past the broadcast day's end: clipped
        for m in range(s, e):
            slots[m] = b.pool
    out, start = [], 0
    for m in range(1, 1441):
        if m == 1440 or slots[m] != slots[start]:
            out.append((start, m, slots[start]))
            start = m
    return out


def _next_whole(items, anchor, at):
    """Index of the item a pool's loop starts next at or after time at."""
    live = _playable(items)
    if not live:
        return None
    cur = now_playing(items, anchor, at)
    order = [i for i, _ in live]
    k = order.index(cur[0])
    if cur[1] > 1.0:                             # mid-item: start the next one whole
        k = (k + 1) % len(order)
    return k


def broadcast_day(day, blocks, default, pools, tz, day_start: int):
    """Programmes (start, end, Item) for the broadcast day that starts on date day."""
    from datetime import timedelta
    t0 = _wall(day, day_start, tz)
    t_end = _wall(day + timedelta(days=1), day_start, tz)
    out, t = [], t0
    for s_min, e_min, pool in day_segments(blocks, default, day.weekday(), day_start):
        seg_s = _wall(day, day_start + s_min, tz)
        seg_e = _wall(day, day_start + e_min, tz) if e_min < 1440 else t_end
        start = max(t, seg_s)
        if start >= seg_e:
            continue
        items, anchor = pools.get(pool) or pools.get(default) or ([], 0.0)
        k = _next_whole(items, anchor, start)
        if k is None:
            continue
        live = [it for _, it in _playable(items)]
        while start < seg_e and start < t_end:
            it = live[k]
            end = min(start + it.duration, t_end)
            out.append((start, end, it))
            start = end
            k = (k + 1) % len(live)
        t = start
    return out


def scheduled_programmes(blocks, default, pools, tz_name: str, day_start: int, start: float, end: float):
    """Programmes covering [start, end) for a scheduled channel; the first may begin before start."""
    from datetime import datetime, timedelta
    tz = _local_tz(tz_name)
    local = datetime.fromtimestamp(start, tz)
    day = local.date() if local.hour * 60 + local.minute >= day_start else local.date() - timedelta(days=1)
    out = []
    while True:
        progs = broadcast_day(day, blocks, default, pools, tz, day_start)
        out.extend(p for p in progs if p[1] > start and p[0] < end)
        if _wall(day + timedelta(days=1), day_start, tz) >= end or len(out) > 5000:
            return out
        day += timedelta(days=1)
