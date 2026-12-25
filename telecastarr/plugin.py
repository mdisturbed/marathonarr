"""Telecastarr: loops your own media folders and public domain films as TV-style Dispatcharr channels.

Nothing is started when this class is built: Dispatcharr builds it in every process. The
long-running part (local playback and the regular rescan) starts in on_leader_acquired.
"""
from __future__ import annotations

try:                                    # inside Dispatcharr this file is <package>.plugin
    from .mtn import VERSION
    from .mtn.config import load_config
    from .mtn.dispatcharr import Adapter
    from .mtn.service import (apply_channels, preview_text, refresh_once, remove_all,
                              run_service, status_text)
    from .mtn.state import Store
except ImportError:                     # run directly by the tests
    from mtn import VERSION
    from mtn.config import load_config
    from mtn.dispatcharr import Adapter
    from mtn.service import (apply_channels, preview_text, refresh_once, remove_all,
                             run_service, status_text)
    from mtn.state import Store


class Plugin:
    name = "Telecastarr"
    version = VERSION
    description = ("Turns your own movies and shows into TV-style channels with guide data: whole "
                   "folders, smart picks from your library (decade, genre, family, actor...), "
                   "holiday channels and weekly schedules. Also makes channels from public domain "
                   "and Creative Commons films at the Internet Archive, NASA, Open Images and the "
                   "Library of Congress.")
    author = "mdisturbed"

    fields = [
        {"id": "about", "label": "How it works", "type": "info",
         "description": ("After you enable the plugin for the first time, restart the Dispatcharr "
                         "container once; channels don't play until then. Then list your channels, "
                         "press Preview, then Apply. A channel can loop one "
                         "folder, pick from your whole library (smart:), play public domain "
                         "films (archive:, nasa:, openimages:, loc:), or follow a weekly "
                         "schedule built from other channels (schedule:). Titles, genres, "
                         "ratings and years come from .nfo files or file names. Folders must be "
                         "mapped into the Dispatcharr container; the plugin only reads them. Only "
                         "channels this plugin created are ever changed or removed.")},
        {"id": "channels", "label": "Channels", "type": "text", "default": "", "rows": 10,
         "placeholder": ("Tulsa King = /library/TV/Tulsa King\n"
                         "80s Movies = smart: kind movies; decade 1980s; order shuffle\n"
                         "Cartoons = smart: genre Animation; family; hidden\n"
                         "Sitcoms = smart: kind shows; genre Comedy; hidden\n"
                         "Film Noir = archive: collection:Film_Noir; years 1940-1959\n"
                         "Space = nasa: apollo\n"
                         "Saturday TV = schedule: Sat 07:00-12:00 Cartoons; daily 19:00-23:00 Sitcoms"),
         "help_text": ("One per line: Name = what it plays. Add = 3105 at the end to pin a channel "
                       "number. What it plays is a folder, smart: followed by filters (kind, "
                       "decade, years, genre, not genre, family, rating, collection, actor, "
                       "director, tag, match, in), or schedule: followed by time blocks that name "
                       "other channels. Public domain channels are archive: and a search, nasa: and "
                       "a search, openimages: newsreels or nature, and loc: for the National Film "
                       "Registry; they take years, match, not match and items. After any but "
                       "schedule: you can add order (episodes, "
                       "shuffle, year, title), dates (thanksgiving..newyear, 12-01..12-25) and "
                       "hidden (a pool for schedules with no channel of its own). Separate the "
                       "parts with semicolons. The README lists every option.")},
        {"id": "library_folders", "label": "Library folders", "type": "text", "default": "",
         "rows": 3, "placeholder": "/library/Movies\n/library/TV",
         "help_text": ("Folders that smart: channels pick from, one per line, as the container "
                       "sees them. Each is scanned once per rescan and shared by every smart "
                       "channel.")},
        {"id": "order", "label": "Play order", "type": "select", "default": "episodes",
         "options": [{"value": "episodes", "label": "Episodes in order"},
                     {"value": "shuffle", "label": "Shuffled (fixed order)"}],
         "help_text": ("For channels that don't set their own order. Episodes in order plays "
                       "season by season, episode by episode, with several shows taking turns; "
                       "movies by title. Shuffled mixes the items once and keeps that order, so "
                       "the guide stays stable.")},
        {"id": "group", "label": "Channel group", "type": "string", "default": "Telecastarr"},
        {"id": "start_number", "label": "Starting channel number", "type": "number", "default": 3100},
        {"id": "playback", "label": "Playback", "type": "select", "default": "direct",
         "options": [{"value": "direct", "label": "Play files as they are"},
                     {"value": "convert", "label": "Convert everything to one format"}],
         "help_text": ("Play files as they are keeps each file's own picture, sound and size. A "
                       "channel streams in one video and one audio codec (its most common ones), "
                       "so only a file in another codec, such as one HEVC season on an H.264 "
                       "channel, has that part converted to match. Convert everything makes "
                       "every item the same size and format.")},
        {"id": "height", "label": "Picture size", "type": "select", "default": "1080",
         "options": [{"value": "720", "label": "720p"}, {"value": "1080", "label": "1080p"}],
         "help_text": "With Convert everything, every item is converted to this size."},
        {"id": "encoder", "label": "Video conversion", "type": "select", "default": "auto",
         "options": [{"value": "auto", "label": "Automatic (Intel graphics if available)"},
                     {"value": "vaapi", "label": "Intel graphics (VAAPI)"},
                     {"value": "cpu", "label": "Processor only"}],
         "help_text": ("Intel graphics needs /dev/dri passed into the Dispatcharr container. If it "
                       "is missing or fails, the processor is used. Status shows which is in use.")},
        {"id": "copy_when_matching", "label": "Join matching files without converting",
         "type": "boolean", "default": True,
         "help_text": ("When every file on a channel is H.264 with the same size and audio, they "
                       "are joined as they are, which costs almost nothing. Turn off if such a "
                       "channel stutters between items.")},
        {"id": "head_start", "label": "Start buffer (seconds)", "type": "number", "default": 30,
         "help_text": ("When a channel starts, this much is sent at once so Dispatcharr has a "
                       "buffer to play from; then it plays at normal speed. 0 turns it off. To "
                       "have viewers start that far back, set Dispatcharr's New Client Buffer "
                       "(Settings, Proxy) to the same number.")},
        {"id": "web_items", "label": "Videos per public domain channel", "type": "number",
         "default": 20,
         "help_text": ("How many videos an archive:, nasa:, openimages: or loc: channel holds at a "
                       "time. A few are swapped every day, and a channel of short clips takes more. "
                       "Add items 40 to a channel's line to set its own. Videos play from their own "
                       "sites and nothing is stored. Only items marked public domain or Creative "
                       "Commons play; that label is the uploader's or the site's own claim, and "
                       "these videos carry no age ratings.")},
        {"id": "play_strm", "label": "Play .strm files", "type": "boolean", "default": True,
         "help_text": ("A .strm file holds a web address; the plugin plays that address. "
                       "Turn off to skip these files.")},
        {"id": "time_zone", "label": "Time zone for schedules", "type": "string", "default": "",
         "placeholder": "America/New_York",
         "help_text": ("Used for schedule: blocks and holiday dates. Leave empty to use the "
                       "container's time zone (the TZ variable).")},
        {"id": "day_start", "label": "Broadcast day starts at", "type": "string", "default": "05:00",
         "help_text": ("Schedules plan one day at a time from this hour, so a late movie that runs "
                       "past midnight finishes before the next day's blocks begin.")},
        {"id": "channel_logos", "label": "Look up show logos", "type": "boolean", "default": True,
         "help_text": ("A channel that plays one TV show gets the show's logo from TVmaze "
                       "(tvmaze.com, no account needed), using the show's ids from tvshow.nfo "
                       "when it has them. Add logo https://... to a channel's line to choose its "
                       "logo yourself. A logo you pick in Dispatcharr is never replaced.")},
        {"id": "check_minutes", "label": "Rescan folders every (minutes)", "type": "number",
         "default": 360},
        {"id": "render_node", "label": "Intel graphics device", "type": "string",
         "default": "/dev/dri/renderD128",
         "help_text": "Change only if the container shows the graphics chip under another name."},
        {"id": "port", "label": "Local port", "type": "number", "default": 8800,
         "help_text": "Used inside the container only. Change it only if something else uses it."},
    ]

    actions = [
        {"id": "preview", "label": "Preview", "button_label": "Preview", "button_color": "blue",
         "button_variant": "outline",
         "description": "Shows the channels and numbers Apply would create. Changes nothing."},
        {"id": "apply", "label": "Apply", "button_label": "Apply", "button_color": "green",
         "description": ("Creates or updates the channels, removes channels taken off the list, "
                         "then starts a scan.")},
        {"id": "refresh", "label": "Rescan now", "button_label": "Rescan", "button_color": "blue",
         "async": True,
         "description": ("Scans the folders and public domain sources and measures new files. Runs in "
                         "the background; it also runs by itself.")},
        {"id": "status", "label": "Status", "button_label": "Status", "button_color": "gray",
         "description": "What each channel holds, what is on now, and the last problem."},
        {"id": "remove", "label": "Remove", "button_label": "Remove", "button_color": "red",
         "description": "Deletes this plugin's channels and guide entries. Your files are not touched.",
         "confirm": {"required": True, "title": "Remove all Telecastarr channels?",
                     "message": ("This deletes the channels and guide entries this plugin created. "
                                 "Your media folders are not touched.")}},
    ]

    # outbound_network: the addresses inside the user's own .strm files, show logos from TVmaze,
    # and, only for channels that name them, the four public domain sources (mtn/sources).
    # Nothing is installed or bundled.
    capabilities = ["persistent_service", "network_listener", "subprocess", "outbound_network",
                    "background_tasks"]

    def __init__(self) -> None:
        self._adapter_factory = Adapter.real

    # -- actions ---------------------------------------------------------------------------
    def run(self, action, params, context):
        action = (action or "").lower()
        logger = context.get("logger")
        log = (lambda m: logger.info("telecastarr: %s", m)) if logger else (lambda m: None)
        try:
            cfg, errs = load_config(dict(context.get("settings") or {}), context.get("data_dir"))
            store = Store(cfg.state_dir)
            if action == "status":
                return {"status": "ok", "message": status_text(cfg, store)}
            if action not in ("preview", "apply", "refresh", "remove"):
                return {"status": "error", "message": f"Unknown action '{action}'"}
            adapter = self._adapter_factory()
            if action == "preview":
                return {"status": "ok", "message": preview_text(cfg, errs, store, adapter)}
            if action == "remove":
                return {"status": "ok", "message": remove_all(cfg, store, adapter),
                        "_dispatcharr": {"refresh": "ui"}}
            if action == "apply":
                done, problems = apply_channels(cfg, errs, store, adapter)
                lines = done + [f"PROBLEM: {p}" for p in problems]
                if done and store.read().keys():
                    queued = False
                    dispatch = context.get("dispatch_task")
                    if callable(dispatch):
                        try:
                            dispatch("refresh", {})
                            queued = True
                        except Exception as exc:
                            log(f"could not queue a scan: {exc}")
                    lines.append("A scan has started; press Status to follow it." if queued else
                                 "Press Rescan to scan them, then Status to follow it.")
                status = "ok" if done and not problems else "partial" if done else "error"
                return {"status": status, "message": "\n".join(lines) or "Nothing to do."}
            if not store.read().keys():
                return {"status": "error", "message": "Nothing is set up yet. Press Apply first."}
            rep = refresh_once(cfg, store, adapter, log=log, progress=context.get("report_progress"))
            if rep.busy:
                return {"status": "ok", "message": rep.summary()}
            bad = any(("skipped" in v or "no playable" in v or "not scanned" in v or "matches" in v)
                      for v in rep.per_channel.values())
            return {"status": "error" if rep.problem else "partial" if bad else "ok",
                    "message": rep.summary()}
        except Exception as exc:                       # report, never crash the task runner
            if logger:
                logger.exception("telecastarr: %s failed", action)
            return {"status": "error", "message": f"{action} failed: {exc}"}

    # -- service ---------------------------------------------------------------------------
    def on_leader_acquired(self, context):
        logger = context.get("logger")
        log = (lambda m: logger.info("telecastarr: %s", m)) if logger else (lambda m: None)
        get_settings, dispatch = context["get_settings"], context["dispatch_scheduled_task"]
        data_dir = context.get("data_dir")             # same storage as the actions use

        def target(stop_event):
            run_service(stop_event=stop_event, get_settings=get_settings, dispatch=dispatch,
                        log=log, data_dir=data_dir)

        context["start_service"](target, name="telecastarr")

    def on_leader_lost(self, context):
        return None                                    # the service closes itself on its stop event

    def stop(self, context=None):
        return None
