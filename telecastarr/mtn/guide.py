"""Writes the XMLTV file Dispatcharr reads for this plugin's guide source.

Taken from YouTube Channels 0.3.1 (ytc/guide.py), with episode titles, episode numbers,
years and categories added.
"""
from __future__ import annotations

import os
from datetime import datetime, timezone
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

GENERATOR = "Telecastarr"


def _stamp(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y%m%d%H%M%S +0000")


def programme_xml(tvg_id: str, start: float, end: float, it) -> list:
    out = [f'  <programme start="{_stamp(start)}" stop="{_stamp(end)}" channel={quoteattr(str(tvg_id))}>',
           f"    <title>{escape(it.title or 'Untitled')}</title>"]
    if getattr(it, "sub_title", ""):
        out.append(f"    <sub-title>{escape(it.sub_title)}</sub-title>")
    out.append(f"    <desc>{escape(it.description or it.sub_title or it.title or '')}</desc>")
    if getattr(it, "year", None):
        out.append(f"    <date>{int(it.year)}</date>")
    season, episode = getattr(it, "season", None), getattr(it, "episode", None)
    if episode is not None:
        out.append("    <category>Series</category>")
        s = f"{season - 1}" if season and season > 0 else ""
        out.append(f'    <episode-num system="xmltv_ns">{s}.{episode - 1 if episode > 0 else 0}.</episode-num>')
        if season is not None:
            out.append(f'    <episode-num system="onscreen">S{season:02d}E{episode:02d}</episode-num>')
    elif getattr(it, "year", None):
        out.append("    <category>Movie</category>")
    out.append("  </programme>")
    return out


def write_guide_file(path, channels) -> None:
    """channels: list of (tvg_id, display name, [(start, end, Item), ...]). Written atomically."""
    out = ['<?xml version="1.0" encoding="UTF-8"?>', f'<tv generator-info-name="{GENERATOR}">']
    for tvg_id, name, _ in channels:
        out.append(f"  <channel id={quoteattr(str(tvg_id))}><display-name>{escape(name or str(tvg_id))}"
                   f"</display-name></channel>")
    for tvg_id, _, progs in channels:
        for start, end, it in progs:
            out.extend(programme_xml(tvg_id, start, end, it))
    out.append("</tv>")
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_name(p.name + ".saving")
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write("\n".join(out) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, p)


def ensure_guide_file(path) -> None:
    """Make sure a valid (possibly empty) guide file exists, so the source can always be read."""
    if not Path(path).exists():
        write_guide_file(path, [])
