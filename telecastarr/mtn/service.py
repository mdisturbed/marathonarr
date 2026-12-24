"""What the plugin's actions and its background service do. No Dispatcharr imports.

The shape follows YouTube Channels 0.3.1 (ytc/service.py): Preview, Apply, Refresh, Status and
Remove, plus the leader's loop that serves streams and queues the regular refresh. Refresh
scans folders instead of downloading videos.
"""
from __future__ import annotations

import contextlib
import fcntl
import os
import threading
import time
from datetime import date, datetime
from dataclasses import dataclass, field
from pathlib import Path

from . import VERSION
from .config import Config, load_config
from .dispatcharr import AdapterError
from .encode import can_copy, channel_format, converted_count, detect_encoder
from .guide import write_guide_file
from . import logos as logo_source
from .playout import PlayoutServer, upcoming
from .probe import ProbeCache, ProbeError
from .rules import matches, next_start, on_air, window_for
from .schedule import Item, _local_tz, now_playing, programmes
from .sources import folder as folder_source
from .sources import public
from .sources.web import Cache, SourceError, Web
from .state import StateError, Store, replace_items, schedule_to_dict

GUIDE_HOURS = 48
MAX_GUIDE_ROWS = 1500          # per channel
USER_AGENT = f"Telecastarr/{VERSION} (+https://github.com/mdisturbed/telecastarr)"


@dataclass
class RefreshReport:
    per_channel: dict = field(default_factory=dict)
    problem: str | None = None
    busy: bool = False

    def summary(self) -> str:
        if self.busy:
            return "A refresh is already running; press Status to follow it."
        if self.problem:
            return self.problem
        return "; ".join(f"{name}: {msg}" for name, msg in self.per_channel.items()) or \
            "No channels are set up."


def guide_path(cfg: Config) -> Path:
    return cfg.state_dir / "guide.xml"


def _hours(seconds: float) -> str:
    h = seconds / 3600
    return f"{h:.1f} h" if h < 100 else f"{h:.0f} h"


def assign_numbers(specs, start_number: int, recorded: dict) -> dict:
    """key -> channel number. Pinned numbers win, recorded numbers are kept, the rest fill up."""
    out, used = {}, set()
    for s in specs:
        if s.pinned_number is not None:
            out[s.key] = s.pinned_number
            used.add(s.pinned_number)
    for s in specs:
        n = recorded.get(s.key)
        if s.key not in out and n is not None and n not in used:
            out[s.key] = n
            used.add(n)
    n = start_number
    for s in specs:
        if s.key in out:
            continue
        while n in used:
            n += 1
        out[s.key] = n
        used.add(n)
    return out


def today_for(cfg: Config, now: float):
    """The calendar day in the plugin's time zone, for holiday windows."""
    return datetime.fromtimestamp(now, _local_tz(cfg.time_zone)).date()


def _day(d) -> str:
    return f"{d:%a %b} {d.day}"


def signature(spec) -> str:
    """What a channel plays from; when it changes, the channel starts its loop over."""
    if spec.source == "folder":
        return spec.target
    if spec.source == "schedule":
        return "schedule"
    f = spec.rule.filters
    extra = f" not match {f.not_words!r}" if f.not_words else ""
    if spec.source == "smart":
        return "smart:" + repr(f) + extra
    return f"{spec.source}:{spec.target}|{f.years}|{f.words!r}" + extra


def order_for(cfg: Config, spec) -> str:
    return (spec.rule.options.order if spec.rule and spec.rule.options.order else None) or cfg.order


def listed_for(spec) -> tuple:
    """The 'in' list of a smart channel, for 'order listed'."""
    return spec.rule.filters.folders if spec.rule and spec.rule.filters else ()


def season_text(spec, today) -> str:
    """'' for a channel with no dates, otherwise when it is on the air."""
    if not spec.dates:
        return ""
    if on_air(spec.dates, today):
        for y in (today.year - 1, today.year):
            s, e = window_for(spec.dates, y)
            if s <= today <= e:
                return f"on the air now, until {_day(e)}"
        return "on the air now"
    nxt = next_start(spec.dates, today)
    return f"off the air until {_day(nxt)}" if nxt else "off the air"


def web_cache_path(cfg: Config) -> Path:
    return cfg.state_dir / "web-cache.json"


class Library:
    """Scans each library folder once per run and hands each channel its own entries. Public
    domain channels get theirs from the web client, which remembers what the sites said."""

    def __init__(self, cfg: Config, web: Web | None = None, today=None):
        self.cfg, self.web, self.today, self._scans = cfg, web, today, {}

    def _scan(self, root: str):
        if root not in self._scans:
            try:
                self._scans[root] = folder_source.scan(root, play_strm=self.cfg.play_strm,
                                                       id_prefix=root.rstrip("/") + "/")
            except folder_source.FolderError as exc:
                self._scans[root] = exc
        got = self._scans[root]
        if isinstance(got, Exception):
            raise got
        return got

    def entries(self, spec):
        """Entries for a channel. Raises FolderError or SourceError when a folder or site can't be read,
        so a channel keeps what it had rather than shrinking because a drive is missing."""
        if spec.web:
            wanted = spec.rule.options.items or self.cfg.web_items
            return public.entries(self.web, spec, signature(spec), wanted, self.today)
        if spec.source == "folder":
            return folder_source.scan(spec.target, play_strm=self.cfg.play_strm)
        if not self.cfg.library_folders:
            raise folder_source.FolderError("no library folders are set yet (see Library folders)")
        out = []
        for root in self.cfg.library_folders:
            out.extend(e for e in self._scan(root) if matches(e, spec.rule.filters))
        return out


def _own(cfg: Config):
    """Channels that get a Dispatcharr channel of their own (pools for schedules don't)."""
    return [s for s in cfg.channels if not s.hidden]


def _plan(cfg: Config, st, adapter):
    recorded = {cs.key: cs.dispatcharr.get("number") for cs in st.channels()}
    numbers = assign_numbers(_own(cfg), cfg.start_number, recorded)
    owned = {cs.dispatcharr.get("channel_id") for cs in st.channels()} - {None}
    clashes = adapter.number_clashes(sorted(set(numbers.values())), owned)
    wanted = {s.key for s in cfg.channels}
    dropped = [cs for cs in st.channels() if cs.key not in wanted]
    return numbers, clashes, dropped


def _counts(entries) -> str:
    strm = sum(1 for e in entries if e.kind == "url")
    what = f"{len(entries) - strm} video file(s)"
    return what + (f" and {strm} .strm file(s)" if strm else "")


def _pool_names(spec) -> str:
    sched = spec.rule.schedule
    names = []
    for n in [b.pool_name for b in sched.blocks] + [sched.default_name]:
        if n and n not in names:
            names.append(n)
    return ", ".join(names)


def _preview_web(cfg, s, web, verb, n) -> str:
    """Preview's line for a public domain channel: one search, nothing kept."""
    try:
        found = public.count(web, s)
    except SourceError as exc:
        return f"PROBLEM: {s.name}: {exc}"
    wanted = s.rule.options.items or cfg.web_items
    size = f"at least {wanted} at a time, changing a little every day"
    if s.hidden:
        return (f"{s.name} is a pool for schedules: {found}, {size} ({order_for(cfg, s)} order). It gets "
                "no channel of its own.")
    return (f"{s.name} {verb} channel {n} in group '{cfg.group}': {found}; {size} "
            f"({order_for(cfg, s)} order).")


def preview_text(cfg: Config, parse_errors, store: Store, adapter, clock=time.time, web=None) -> str:
    try:
        st = store.read()
    except StateError as exc:
        return f"Cannot read the plugin's state: {exc}"
    numbers, clashes, dropped = _plan(cfg, st, adapter)
    today, lib, lines = today_for(cfg, clock()), Library(cfg), []
    web = web or Web(Cache(web_cache_path(cfg), read_only=True), USER_AGENT, clock=clock, timeout=15, tries=1)
    for s in cfg.channels:
        n = numbers.get(s.key)
        verb = "keeps" if st.has(s.key) and not st.channel(s.key).hidden else "would get"
        if n is not None and n in clashes:
            lines.append(f"PROBLEM: {s.name} wants channel {n}, already used by '{clashes[n]}'.")
            continue
        if s.source == "schedule":
            blocks = len(s.rule.schedule.blocks)
            lines.append(f"{s.name} {verb} channel {n} in group '{cfg.group}', following a schedule of "
                         f"{blocks} block(s) that plays {_pool_names(s)}.")
            continue
        if s.web:
            line, season = _preview_web(cfg, s, web, verb, n), season_text(s, today)
            lines.append(line + (f" It is {season}." if season and not s.hidden else ""))
            continue
        try:
            entries = lib.entries(s)
        except folder_source.FolderError as exc:
            lines.append(f"PROBLEM: {s.name}: {exc}")
            continue
        if s.source == "smart" and not entries:
            lines.append(f"PROBLEM: {s.name}: nothing in your library folders matches.")
            continue
        where = f"from {s.target}" if s.source == "folder" else "from your library folders"
        order = order_for(cfg, s)
        if s.hidden:
            lines.append(f"{s.name} is a pool for schedules, with {_counts(entries)} {where} "
                         f"({order} order). It gets no channel of its own.")
            continue
        line = (f"{s.name} {verb} channel {n} in group '{cfg.group}', playing {_counts(entries)} "
                f"{where}")
        line += f" ({order} order)." if s.source == "smart" or order != cfg.order else "."
        season = season_text(s, today)
        if season:
            line += f" It is {season}."
        lines.append(line)
    lines += [f"{cs.name or cs.key} would be removed (no longer in settings). Your files are never touched."
              for cs in dropped]
    lines += [f"PROBLEM: {e}" for e in parse_errors]
    if not cfg.channels and not dropped:
        lines.append("No channels are listed yet.")
    lines.append("Nothing was changed.")
    return "\n".join(lines)


def _source_problem(cfg: Config, spec):
    if spec.source == "folder" and not os.path.isdir(spec.target):
        return (f"{spec.target} is not a folder this container can see "
                "(is the media folder mapped into the Dispatcharr container?)")
    if spec.source == "smart":
        if not cfg.library_folders:
            return "no library folders are set yet (see Library folders)"
        missing = [f for f in cfg.library_folders if not os.path.isdir(f)]
        if missing:
            return (f"library folder {missing[0]} is not a folder this container can see "
                    "(is it mapped into the Dispatcharr container?)")
    return None


def _sync(cfg: Config, spec, number, store: Store, adapter, today):
    """Bring one channel's state and its Dispatcharr channel in line. Returns (done, problem)."""
    with store.txn() as st:
        was_new = not st.has(spec.key)
        cs = st.channel(spec.key)
        sig = signature(spec)
        if cs.target and cs.target != sig:
            cs.items, cs.last_scan = [], None             # plays from somewhere else: start over
        cs.name, cs.source, cs.target = spec.name, spec.source, sig
        cs.schedule = schedule_to_dict(spec.rule.schedule) if spec.source == "schedule" else {}
        cs.hidden = spec.hidden
        if spec.hidden:
            adapter.remove_channel(cs.dispatcharr)
            cs.dispatcharr, cs.off_until = {}, None
            return f"{spec.name} is a pool for schedules (no channel of its own)", None
        if spec.dates and not on_air(spec.dates, today):
            nxt = next_start(spec.dates, today)
            adapter.remove_channel(cs.dispatcharr)
            cs.dispatcharr, cs.off_until = {"number": number}, nxt.isoformat() if nxt else None
            when = f" until {_day(nxt)}" if nxt else ""
            return f"{spec.name} is off the air{when}; channel {number} is kept for it", None
        cs.off_until = None
        try:
            cs.dispatcharr = adapter.ensure_channel(cs, number, cfg.group, cfg.port, guide_path(cfg))
        except AdapterError as exc:
            if was_new:
                st.remove_channel(spec.key)
            return None, f"{spec.name}: {exc}"
    return f"{spec.name} -> channel {number}", None


def apply_channels(cfg: Config, parse_errors, store: Store, adapter, clock=time.time):
    """Create or update the Dispatcharr channels. Returns (done lines, problem lines)."""
    done, problems = [], list(parse_errors)
    try:
        st = store.read()
    except StateError as exc:
        return [], [str(exc)] + problems
    numbers, clashes, dropped = _plan(cfg, st, adapter)
    today = today_for(cfg, clock())
    for s in cfg.channels:
        n = numbers.get(s.key)
        if n is not None and n in clashes:
            problems.append(f"{s.name}: channel number {n} is already used by '{clashes[n]}'")
            continue
        err = _source_problem(cfg, s)
        if err:
            problems.append(f"{s.name}: {err}")
            continue
        try:
            line, prob = _sync(cfg, s, n, store, adapter, today)
        except Exception as exc:                      # a Dispatcharr write failed; keep going
            line, prob = None, f"{s.name}: {exc}"
        if line:
            done.append(line)
        if prob:
            problems.append(prob)
    for cs in dropped:
        with store.txn() as st:
            adapter.remove_channel(st.channel(cs.key).dispatcharr)
            st.remove_channel(cs.key)
        done.append(f"{cs.name or cs.key} removed (no longer in settings)")
    with store.txn() as st:
        st.enabled = bool(st.keys())
    adapter.remove_epg_source_if_empty()
    return done, problems


def build_items(entries, probes: ProbeCache, order: str, seed: str, log, listed=()):
    """Measure each entry and return (items in play order, number skipped, first problem)."""
    ordered = folder_source.order_entries(entries, order, seed, listed)
    items, skipped, first = [], 0, None
    for e in ordered:
        try:
            pr = probes.get(e.source_file, e.path, e.kind == "url")
        except ProbeError as exc:
            skipped += 1
            first = first or f"{Path(e.source_file).name}: {exc}"
            log(f"skipping {e.source_file}: {exc}")
            continue
        items.append(Item(video_id=e.item_id, title=e.title, description=e.description,
                          duration=pr.duration, path=e.path, sub_title=e.sub_title,
                          season=e.season, episode=e.episode, year=e.year, kind=e.kind,
                          sig=pr.sig, has_audio=pr.has_audio))
    return items, skipped, first


def refresh_once(cfg: Config, store: Store, adapter, clock=time.time, log=None, progress=None,
                 run=None, logo_fetch=None, web=None) -> RefreshReport:
    """Rescan folders and public domain sources, measure new files, check the encoder, rewrite guides."""
    log = log or (lambda msg: None)
    rep = RefreshReport()
    try:
        cfg.state_dir.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        rep.problem = f"cannot use the plugin's data folder {cfg.state_dir}: {exc.strerror or exc}"
        return rep
    with open(cfg.state_dir / ".refresh.lock", "a+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            rep.busy = True
            return rep
        try:
            return _refresh_locked(cfg, store, adapter, clock, log, progress, rep, run, logo_fetch, web)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _seasons(cfg: Config, store: Store, adapter, today, rep, log):
    """Put dated channels on or off the air when their window opens or closes."""
    st = store.read()
    turning = [s for s in cfg.channels if s.dates and not s.hidden and st.has(s.key)
               and on_air(s.dates, today) != bool(st.channel(s.key).dispatcharr.get("channel_id"))]
    if not turning:
        return
    numbers, clashes, _ = _plan(cfg, st, adapter)
    for s in turning:
        n = numbers.get(s.key)
        if n in clashes:
            rep.per_channel[s.name] = f"cannot come on the air: channel {n} is used by '{clashes[n]}'"
            continue
        try:
            line, prob = _sync(cfg, s, n, store, adapter, today)
        except Exception as exc:
            line, prob = None, str(exc)
        log(f"seasonal: {line or prob}")
        rep.per_channel[s.name] = line or prob


def show_of(spec, entries):
    """(title, ids) of the TV show a folder channel plays, or None when it isn't one show."""
    if spec.source != "folder":
        return None
    eps = [e for e in entries if e.media == "episode"]
    if not eps or len(eps) * 2 < len(entries):
        return None
    counts: dict = {}
    for e in eps:
        counts[e.title] = counts.get(e.title, 0) + 1
    title = max(sorted(counts), key=lambda t: counts[t])
    if counts[title] * 2 < len(eps):
        return None                                    # several shows: no single logo
    info = folder_source.read_show_nfo(Path(spec.target) / "tvshow.nfo")
    return title, dict(info.get("ids") or {})


def _logos(cfg, store, adapter, found: dict, now: float, log, rep, fetch=None):
    """Give each channel its logo: the one on its line, else its show's from TVmaze."""
    day = 86400
    for spec in cfg.channels:
        if spec.hidden:
            continue
        st = store.read()
        if not st.has(spec.key):
            continue
        cs = st.channel(spec.key)
        want = spec.rule.options.logo if spec.rule and spec.rule.options.logo else None
        note, title = "from the channel's line", None
        if not want and cfg.channel_logos and spec.key in found:
            show = show_of(spec, found[spec.key])
            if show:
                title, ids = show
                old = cs.logo or {}
                fresh = old.get("for") == title and (
                    old.get("url") or now - (old.get("checked") or 0) < logo_source.RETRY_DAYS * day)
                if fresh:
                    want, note = old.get("url"), old.get("note", "")
                else:
                    try:
                        want, note = logo_source.lookup(fetch or logo_source.make_fetch(USER_AGENT),
                                                        title, ids)
                    except Exception as exc:            # TVmaze unreachable: try again next scan
                        note = f"TVmaze could not be reached ({str(exc)[:120]}); trying again at the next scan"
                        log(f"logo for {spec.name}: {note}")
                        with store.txn() as st2:
                            st2.channel(spec.key).logo = dict(old, note=note, **{"for": None}) \
                                if not old.get("url") else old
                        continue
        if not want and not title:
            continue
        logo_id = None
        if want and cs.dispatcharr.get("channel_id"):
            try:
                logo_id = adapter.set_logo(cs, want)
            except Exception as exc:
                log(f"logo for {spec.name}: {exc}")
        with store.txn() as st2:
            c2 = st2.channel(spec.key)
            c2.logo = {"url": want, "note": note, "for": title, "checked": now}
            if logo_id:
                c2.dispatcharr["logo_id"] = logo_id


def _save_web(web, now, log) -> None:
    try:
        web.cache.save(now)
    except OSError as exc:
        log(f"web cache: {exc}")


def _keep_on_air(cs, items: list, now: float) -> list:
    """A public domain channel swaps videos every day. The one on the air now stays until the
    next scan after it ends, so nobody's film stops half-way."""
    cur = now_playing(cs.items, cs.anchor, now)
    if not items or cur is None or any(i.video_id == cs.items[cur[0]].video_id for i in items):
        return items
    return [cs.items[cur[0]]] + items


def _refresh_locked(cfg, store, adapter, clock, log, progress, rep, run, logo_fetch=None, web=None):
    try:
        st = store.read()
    except StateError as exc:
        rep.problem = str(exc)
        return rep
    extra = {"run": run} if run else {}
    encoder, note = detect_encoder(cfg.encoder, cfg.render_node, **extra)
    with store.txn() as st:
        st.encoder, st.encoder_note = encoder, note
    _seasons(cfg, store, adapter, today_for(cfg, clock()), rep, log)
    probes = ProbeCache(cfg.state_dir / "probe-cache.json", user_agent=USER_AGENT, **extra)
    wanted = {s.key: s for s in cfg.channels}
    keys = [k for k in st.keys() if k in wanted and wanted[k].source != "schedule"]
    # Your own folders first: they are ready sooner than anything that has to be asked for online.
    keys.sort(key=lambda k: wanted[k].web)
    if web is None:
        web = Web(Cache(web_cache_path(cfg)), USER_AGENT, clock=clock)
    lib = Library(cfg, web, today_for(cfg, clock()))
    seen_files: set = set()
    unread = False
    found: dict = {}
    for n, key in enumerate(keys):
        spec = wanted[key]
        if progress:
            progress(int(100 * n / max(1, len(keys))), f"Scanning {spec.name}")
        try:
            entries = lib.entries(spec)
        except (folder_source.FolderError, SourceError) as exc:
            unread = True
            _save_web(web, clock(), log)
            with store.txn() as st:
                st.channel(key).last_error = str(exc)
            rep.per_channel[spec.name] = f"not scanned: {exc} (still playing what it had)"
            continue
        seen_files.update(e.source_file for e in entries)
        found[key] = entries
        before = probes.measured
        items, skipped, first = build_items(entries, probes, order_for(cfg, spec), spec.key, log,
                                             listed_for(spec))
        probes.save()
        now = clock()
        if spec.web:
            _save_web(web, now, log)
            items = _keep_on_air(store.read().channel(key), items, now)
        none_msg = ("nothing in your library folders matches" if spec.source == "smart"
                    else f"no licensed video at {public.label(spec.source)} matches{public.hint(spec.source)}" if spec.web
                    else "no playable files found")
        with store.txn() as st:
            cs = st.channel(key)
            replace_items(cs, items, now)
            cs.last_scan, cs.skipped = now, skipped
            cs.last_error = (f"{skipped} {'video' if spec.web else 'file'}(s) could not be played, first: {first}" if skipped
                             else None) if items else (first or none_msg)
        msg = f"{len(items)} item(s), {_hours(sum(i.duration for i in items))}"
        if probes.measured - before:
            msg += f", {probes.measured - before} measured"
        if skipped:
            msg += f", {skipped} skipped ({first})"
        if not items:
            msg = none_msg + (f" ({first})" if first else "")
        if spec.name in rep.per_channel:
            msg = f"{rep.per_channel[spec.name]}; {msg}"
        rep.per_channel[spec.name] = msg
    if not unread:                 # a drive or site that is away for now keeps its measurements
        probes.forget_missing(seen_files)
    probes.save()
    _logos(cfg, store, adapter, found, clock(), log, rep, fetch=logo_fetch)
    _write_guides(cfg, store, adapter, clock(), rep, log)
    if progress:
        progress(100, "Done")
    return rep


def _guide_rows(cfg, st, cs, now):
    if cs.source == "schedule":
        return upcoming(st, cs, playout_settings(cfg, st), now, GUIDE_HOURS)[:MAX_GUIDE_ROWS]
    return programmes(cs.items, cs.anchor, now, now + GUIDE_HOURS * 3600)[:MAX_GUIDE_ROWS]


def _write_guides(cfg, store, adapter, now, rep, log):
    st = store.read()
    listed = [(cs, _guide_rows(cfg, st, cs, now)) for cs in st.channels()
              if cs.dispatcharr.get("epg_data_id")]
    try:
        write_guide_file(guide_path(cfg), [(str(cs.dispatcharr.get("number")), cs.name or cs.key, progs)
                                           for cs, progs in listed])
    except OSError as exc:
        log(f"guide file: {exc}")
    for cs, progs in listed:
        try:
            adapter.write_guide(cs, progs, now)
        except Exception as exc:
            log(f"guide for {cs.name}: {exc}")
            name = cs.name or cs.key
            rep.per_channel[name] = rep.per_channel.get(name, "") + f" (guide not written: {exc})"


def _on_now(cfg, st, cs, now) -> str:
    if cs.source == "schedule":
        progs = upcoming(st, cs, playout_settings(cfg, st), now, 1)
        it = progs[0][2] if progs and progs[0][0] <= now + 1 else None
    else:
        cur = now_playing(cs.items, cs.anchor, now)
        it = cs.items[cur[0]] if cur else None
    if it is None:
        return "nothing yet (press Refresh)"
    return it.title + (f" - {it.sub_title}" if it.sub_title else "")


def _mode(cfg: Config, items) -> str:
    """How a channel plays, for Status."""
    if cfg.copy_when_matching and can_copy(items):
        return "joined as is"
    fmt = channel_format(items) if cfg.playback == "direct" else None
    if not fmt:
        return "converted while playing"
    live = [it for it in items if it.duration and it.duration > 0]
    n = converted_count(live, fmt)
    if not n:
        return "played as is"
    names = {"h264": "H.264", "hevc": "HEVC", "eac3": "E-AC-3", "ac3": "AC-3", "aac": "AAC",
             "mp3": "MP3", "mp2": "MP2"}
    return (f"played as is in {names.get(fmt[0], fmt[0])} video and {names.get(fmt[1], fmt[1])} "
            f"audio; {n} of {len(live)} item(s) have their other-codec part converted to match")


def status_text(cfg: Config, store: Store, clock=time.time) -> str:
    try:
        st = store.read()
    except StateError as exc:
        return f"Cannot read the plugin's state: {exc}"
    if not st.keys():
        return "Not set up yet. List your channels, then press Preview and Apply."
    now, lines = clock(), []
    for cs in st.channels():
        name = cs.name or cs.key
        if cs.hidden:
            line = (f"{name} (pool for schedules, no channel of its own): {len(cs.items)} item(s), "
                    f"{_hours(cs.total_seconds())} loop")
        elif cs.source == "schedule":
            line = (f"{name}, channel {cs.dispatcharr.get('number', '?')}: follows its schedule; "
                    f"on now: {_on_now(cfg, st, cs, now)}")
        else:
            mode = _mode(cfg, cs.items)
            line = (f"{name}, channel {cs.dispatcharr.get('number', '?')}: {len(cs.items)} item(s), "
                    f"{_hours(cs.total_seconds())} loop, {mode}")
            if cs.off_until:
                line += f"; off the air until {_day(date.fromisoformat(cs.off_until))}"
            else:
                line += f"; on now: {_on_now(cfg, st, cs, now)}"
        if cs.source in public.SOURCES:
            line += f"; from {public.label(cs.source)}"
        if (cs.logo or {}).get("note") and not cs.hidden:
            line += f"; logo {cs.logo['note']}" if cs.logo.get("url") else f"; no logo: {cs.logo['note']}"
        if cs.last_scan:
            line += f"; scanned {int((now - cs.last_scan) / 60)} min ago"
        if cs.last_error:
            line += f"; LAST PROBLEM: {cs.last_error}"
        lines.append(line)
    lines.append(f"Converting with: {st.encoder_note or 'not checked yet (press Refresh)'}.")
    return "\n".join(lines)


def remove_all(cfg: Config, store: Store, adapter) -> str:
    try:
        channels = store.read().channels()
    except StateError:
        channels = []
    for cs in channels:
        adapter.remove_channel(cs.dispatcharr)
    adapter.remove_epg_source_if_empty()
    for name in ("state.json", "probe-cache.json", "web-cache.json", "guide.xml"):
        with contextlib.suppress(OSError):
            (cfg.state_dir / name).unlink()
    return (f"Removed {len(channels)} channel(s) and their guide entries, and cleared the plugin's "
            f"own records. Your media folders were not touched.")


class _Either:
    def __init__(self, *events):
        self._events = events

    def is_set(self) -> bool:
        return any(e.is_set() for e in self._events)


def playout_settings(cfg: Config, st) -> dict:
    # "Processor only" applies at once; otherwise use what the last scan found to work.
    encoder = "cpu" if cfg.encoder == "cpu" else (st.encoder or ("vaapi" if cfg.encoder == "vaapi" else "cpu"))
    return {"height": cfg.height, "encoder": encoder, "render_node": cfg.render_node,
            "copy_when_matching": cfg.copy_when_matching, "user_agent": USER_AGENT,
            "time_zone": cfg.time_zone, "day_start": cfg.day_start, "playback": cfg.playback,
            "head_start": cfg.head_start}


def run_service(stop_event, get_settings, dispatch, log, data_dir, clock=time.time,
                first_refresh_after: float = 60.0, idle_wait: float = 5.0, poll: float = 1.0,
                on_bound=None, popen=None) -> None:
    """The leader's long-running loop: serve streams and queue the regular rescan."""
    while not stop_event.is_set():
        try:
            cfg, _ = load_config(get_settings() or {}, data_dir)
            store = Store(cfg.state_dir)
            enabled = store.read().enabled
        except Exception as exc:
            log(f"service: {exc}")
            stop_event.wait(idle_wait)
            continue
        if not enabled:
            stop_event.wait(idle_wait)
            continue
        cache = {"mtime": None, "st": None}

        def load(store=store, cache=cache):
            try:
                m = os.stat(store.state_path).st_mtime_ns
            except OSError:
                m = None
            if cache["st"] is None or m != cache["mtime"]:
                cache["st"], cache["mtime"] = store.read(), m
            return cache["st"]

        restart = threading.Event()
        state = {"next_refresh": clock() + first_refresh_after, "next_check": clock() + 15,
                 "cfg": cfg}
        extra = {"popen": popen} if popen else {}
        srv = PlayoutServer(load, lambda state=state, load=load: playout_settings(state["cfg"], load()),
                            cfg.port, cfg.state_dir / ".playout", clock=clock, log=log, **extra)
        try:
            srv.bind()
        except OSError as exc:
            log(f"service: cannot listen on 127.0.0.1:{cfg.port}: {exc}")
            stop_event.wait(30)
            continue
        if on_bound:
            on_bound(srv)
        log(f"service: playing on 127.0.0.1:{srv.port}")

        def tick(state=state, restart=restart):
            now = clock()
            cur = state["cfg"]
            if now >= state["next_refresh"]:
                state["next_refresh"] = now + cur.check_minutes * 60
                try:
                    dispatch("refresh", {})
                except Exception as exc:
                    log(f"service: could not queue refresh: {exc}")
            if now >= state["next_check"]:
                state["next_check"] = now + 15
                try:
                    new, _ = load_config(get_settings() or {}, data_dir)
                    if new.port != cur.port or not Store(new.state_dir).read().enabled:
                        restart.set()
                    elif new != cur:
                        state["cfg"] = new       # size, encoder and copy settings apply to new viewers
                except Exception as exc:
                    log(f"service: {exc}")

        try:
            srv.serve_until(_Either(stop_event, restart), tick=tick, poll=poll)
        finally:
            srv.close()
