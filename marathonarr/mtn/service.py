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
from dataclasses import dataclass, field
from pathlib import Path

from . import VERSION
from .config import Config, load_config
from .dispatcharr import AdapterError
from .encode import can_copy, detect_encoder
from .guide import write_guide_file
from .playout import PlayoutServer
from .probe import ProbeCache, ProbeError
from .schedule import Item, now_playing, programmes
from .sources import folder as folder_source
from .state import StateError, Store, replace_items

GUIDE_HOURS = 48
MAX_GUIDE_ROWS = 1500          # per channel
USER_AGENT = f"Marathonarr/{VERSION} (+https://github.com/mdisturbed/marathonarr)"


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


def _plan(cfg: Config, st, adapter):
    recorded = {cs.key: cs.dispatcharr.get("number") for cs in st.channels()}
    numbers = assign_numbers(cfg.channels, cfg.start_number, recorded)
    owned = {cs.dispatcharr.get("channel_id") for cs in st.channels()} - {None}
    clashes = adapter.number_clashes(sorted(set(numbers.values())), owned)
    wanted = {s.key for s in cfg.channels}
    dropped = [cs for cs in st.channels() if cs.key not in wanted]
    return numbers, clashes, dropped


def _quick_count(target: str, play_strm: bool):
    """(video files, .strm files) under a folder, or an error message."""
    try:
        entries = folder_source.scan(target, play_strm=play_strm)
    except folder_source.FolderError as exc:
        return None, str(exc)
    strm = sum(1 for e in entries if e.kind == "url")
    return (len(entries) - strm, strm), None


def preview_text(cfg: Config, parse_errors, store: Store, adapter) -> str:
    try:
        st = store.read()
    except StateError as exc:
        return f"Cannot read the plugin's state: {exc}"
    numbers, clashes, dropped = _plan(cfg, st, adapter)
    lines = []
    for s in cfg.channels:
        n = numbers[s.key]
        counts, err = _quick_count(s.target, cfg.play_strm)
        if n in clashes:
            lines.append(f"PROBLEM: {s.name} wants channel {n}, already used by '{clashes[n]}'.")
        elif err:
            lines.append(f"PROBLEM: {s.name}: {err}")
        else:
            verb = "keeps" if st.has(s.key) else "would get"
            what = f"{counts[0]} video file(s)" + (f" and {counts[1]} .strm file(s)" if counts[1] else "")
            lines.append(f"{s.name} {verb} channel {n} in group '{cfg.group}', playing {what} "
                         f"from {s.target}.")
    lines += [f"{cs.name or cs.key} would be removed (no longer in settings). Your files are never touched."
              for cs in dropped]
    lines += [f"PROBLEM: {e}" for e in parse_errors]
    if not cfg.channels and not dropped:
        lines.append("No channels are listed yet.")
    lines.append("Nothing was changed.")
    return "\n".join(lines)


def apply_channels(cfg: Config, parse_errors, store: Store, adapter):
    """Create or update the Dispatcharr channels. Returns (done lines, problem lines)."""
    done, problems = [], list(parse_errors)
    try:
        st = store.read()
    except StateError as exc:
        return [], [str(exc)] + problems
    numbers, clashes, dropped = _plan(cfg, st, adapter)
    for s in cfg.channels:
        n = numbers[s.key]
        if n in clashes:
            problems.append(f"{s.name}: channel number {n} is already used by '{clashes[n]}'")
            continue
        if not os.path.isdir(s.target):
            problems.append(f"{s.name}: {s.target} is not a folder this container can see "
                            "(is the media folder mapped into the Dispatcharr container?)")
            continue
        try:
            with store.txn() as st:
                cs = st.channel(s.key)
                was_new = not cs.dispatcharr
                if cs.target and cs.target != s.target:
                    cs.items, cs.last_scan = [], None     # a different folder: start over
                cs.name, cs.source, cs.target = s.name, s.source, s.target
                try:
                    cs.dispatcharr = adapter.ensure_channel(cs, n, cfg.group, cfg.port, guide_path(cfg))
                except AdapterError as exc:
                    if was_new:
                        st.remove_channel(s.key)
                    problems.append(f"{s.name}: {exc}")
                    continue
            done.append(f"{s.name} -> channel {n}")
        except Exception as exc:                      # a Dispatcharr write failed; keep going
            problems.append(f"{s.name}: {exc}")
    for cs in dropped:
        with store.txn() as st:
            adapter.remove_channel(st.channel(cs.key).dispatcharr)
            st.remove_channel(cs.key)
        done.append(f"{cs.name or cs.key} removed (no longer in settings)")
    with store.txn() as st:
        st.enabled = bool(st.keys())
    adapter.remove_epg_source_if_empty()
    return done, problems


def build_items(entries, probes: ProbeCache, order: str, seed: str, log):
    """Measure each entry and return (items in play order, number skipped, first problem)."""
    ordered = folder_source.episode_order(entries) if order == "episodes" else \
        folder_source.shuffle_order(entries, seed)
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
                 run=None) -> RefreshReport:
    """Rescan folders, measure new files, check the encoder, rewrite guides."""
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
            return _refresh_locked(cfg, store, adapter, clock, log, progress, rep, run)
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)


def _refresh_locked(cfg, store, adapter, clock, log, progress, rep, run):
    try:
        st = store.read()
    except StateError as exc:
        rep.problem = str(exc)
        return rep
    extra = {"run": run} if run else {}
    encoder, note = detect_encoder(cfg.encoder, cfg.render_node, **extra)
    with store.txn() as st:
        st.encoder, st.encoder_note = encoder, note
    probes = ProbeCache(cfg.state_dir / "probe-cache.json", user_agent=USER_AGENT, **extra)
    wanted = {s.key: s for s in cfg.channels}
    keys = [k for k in st.keys() if k in wanted]
    seen_files: set = set()
    for n, key in enumerate(keys):
        spec = wanted[key]
        if progress:
            progress(int(100 * n / max(1, len(keys))), f"Scanning {spec.name}")
        try:
            entries = folder_source.scan(spec.target, play_strm=cfg.play_strm)
        except folder_source.FolderError as exc:
            with store.txn() as st:
                st.channel(key).last_error = str(exc)
            rep.per_channel[spec.name] = f"not scanned: {exc} (still playing what it had)"
            continue
        seen_files.update(e.source_file for e in entries)
        before = probes.measured
        items, skipped, first = build_items(entries, probes, cfg.order, spec.key, log)
        probes.save()
        now = clock()
        with store.txn() as st:
            cs = st.channel(key)
            replace_items(cs, items, now)
            cs.last_scan, cs.skipped = now, skipped
            cs.last_error = (f"{skipped} file(s) could not be played, first: {first}" if skipped
                             else None) if items else (first or "no playable files found")
        msg = f"{len(items)} item(s), {_hours(sum(i.duration for i in items))}"
        if probes.measured - before:
            msg += f", {probes.measured - before} measured"
        if skipped:
            msg += f", {skipped} skipped ({first})"
        if not items:
            msg = "no playable files found" + (f" ({first})" if first else "")
        rep.per_channel[spec.name] = msg
    probes.forget_missing(seen_files)
    probes.save()
    _write_guides(cfg, store, adapter, clock(), rep, log)
    if progress:
        progress(100, "Done")
    return rep


def _write_guides(cfg, store, adapter, now, rep, log):
    st = store.read()
    listed = [(cs, programmes(cs.items, cs.anchor, now, now + GUIDE_HOURS * 3600)[:MAX_GUIDE_ROWS])
              for cs in st.channels() if cs.dispatcharr.get("epg_data_id")]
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


def status_text(cfg: Config, store: Store, clock=time.time) -> str:
    try:
        st = store.read()
    except StateError as exc:
        return f"Cannot read the plugin's state: {exc}"
    if not st.keys():
        return "Not set up yet. List your folders, then press Preview and Apply."
    now, lines = clock(), []
    for cs in st.channels():
        cur = now_playing(cs.items, cs.anchor, now)
        if cur:
            it = cs.items[cur[0]]
            on = it.title + (f" - {it.sub_title}" if it.sub_title else "")
        else:
            on = "nothing yet (press Refresh)"
        mode = "joined as is" if cfg.copy_when_matching and can_copy(cs.items) else "converted while playing"
        line = (f"{cs.name or cs.key}, channel {cs.dispatcharr.get('number', '?')}: {len(cs.items)} item(s), "
                f"{_hours(cs.total_seconds())} loop, {mode}; on now: {on}")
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
    for name in ("state.json", "probe-cache.json", "guide.xml"):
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
            "copy_when_matching": cfg.copy_when_matching, "user_agent": USER_AGENT}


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
