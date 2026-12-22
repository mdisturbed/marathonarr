"""The folder source: video files and .strm files under one folder become a channel's items.

Titles come from a .nfo file beside each video (as Emby, Jellyfin and Kodi write them),
otherwise from the file name. Nothing here writes to the media folder.
"""
from __future__ import annotations

import hashlib
import os
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from pathlib import Path

VIDEO_EXT = {".mkv", ".mp4", ".m4v", ".avi", ".mov", ".ts", ".m2ts", ".mts", ".wmv", ".webm",
             ".mpg", ".mpeg", ".flv", ".ogv", ".vob"}
STRM_EXT = ".strm"
# Folders Emby, Jellyfin, Plex and Kodi use for extras; their contents are not episodes.
EXTRA_DIRS = {"extras", "featurettes", "behind the scenes", "deleted scenes", "interviews",
              "scenes", "shorts", "trailers", "clips", "other", "sample", "samples", "backdrops",
              "theme-music", "theme music", "specials-extras", ".actors", "@eadir", "#recycle"}
EXTRA_SUFFIX = re.compile(r"[-._ ](trailer|sample|featurette|behindthescenes|deleted|interview|scene|short|other|extra)$",
                          re.I)
MAX_NFO_BYTES = 2 * 1024 * 1024
MAX_STRM_BYTES = 16 * 1024

SXXEXX = re.compile(r"[Ss](\d{1,3})[ ._-]?[Ee](\d{1,4})")
NXNN = re.compile(r"(?<![0-9])(\d{1,2})x(\d{2,3})(?![0-9])")
YEAR = re.compile(r"[(\[ ._-]((?:19|20)\d{2})[)\] ._-]?")
SEASON_DIR = re.compile(r"^(?:season|series|staffel|saison)[ ._-]*(\d{1,3})$", re.I)
NOISE = re.compile(r"\b(480p|576p|720p|1080p|2160p|4k|uhd|hdr|hdr10|dv|web[- .]?dl|webrip|bluray|"
                   r"blu[- .]?ray|brrip|dvdrip|hdtv|remux|x264|x265|h\.?264|h\.?265|hevc|avc|aac|"
                   r"ac3|eac3|dts|ddp?5\.1|atmos|10bit|proper|repack)\b.*$", re.I)


@dataclass(frozen=True)
class Entry:
    item_id: str
    path: str                 # file path, or address for kind "url"
    kind: str                 # "file" or "url"
    source_file: str          # the file on disk (the video or the .strm)
    title: str
    sub_title: str = ""
    description: str = ""
    season: int | None = None
    episode: int | None = None
    year: int | None = None


class FolderError(Exception):
    pass


def item_id(rel: str) -> str:
    return hashlib.sha1(rel.encode("utf-8", "surrogateescape")).hexdigest()[:16]


def _clean(text: str) -> str:
    text = re.sub(r"\s*\[[^\]]*\]", " ", text)          # [release tags]
    text = re.sub(r"(?<=\w)[._]+(?=\w)|_+", " ", text)
    text = NOISE.sub("", text)
    return re.sub(r"\s{2,}", " ", text).strip(" -.")


def parse_name(stem: str, parent: str = "", grandparent: str = "") -> dict:
    """What a file name says: show or movie title, season, episode, episode title, year."""
    out: dict = {}
    m = SXXEXX.search(stem) or NXNN.search(stem)
    if m:
        out["season"], out["episode"] = int(m.group(1)), int(m.group(2))
        show = _clean(stem[:m.start()])
        rest = _clean(re.sub(r"^[Ee]\d{1,4}", "", stem[m.end():]).strip(" ._-"))
        if not show:
            show = _clean(grandparent if SEASON_DIR.match(parent or "") else parent)
        out["title"] = re.sub(r"\s*\((?:19|20)\d{2}\)$", "", show).strip() or stem
        if rest:
            out["sub_title"] = rest
        return out
    y = YEAR.search(" " + stem + " ")
    if y:
        out["year"] = int(y.group(1))
        out["title"] = _clean((" " + stem)[:y.start()]) or _clean(stem)
        return out
    ep = re.match(r"^(?:e|ep|episode)?[ ._-]*(\d{1,3})(?:[ ._-]+(.*))?$", stem, re.I)
    sd = SEASON_DIR.match(parent or "")
    if ep and sd:
        out["season"], out["episode"] = int(sd.group(1)), int(ep.group(1))
        out["title"] = _clean(grandparent) or _clean(parent)
        if ep.group(2):
            out["sub_title"] = _clean(ep.group(2))
        return out
    out["title"] = _clean(stem) or stem
    return out


def _int(text):
    try:
        return int(str(text).strip())
    except (TypeError, ValueError):
        return None


def _xml_root(path: Path):
    """Parse a small local XML file. Files that declare a DTD or entities are refused, so a
    hostile .nfo cannot expand entities; nothing is fetched from outside."""
    if path.stat().st_size > MAX_NFO_BYTES:
        return None
    with open(path, "rb") as fh:
        raw = fh.read()
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        return None
    end = raw.rfind(b">")             # some writers add a URL line after the XML
    return ET.fromstring(raw[:end + 1]) if end >= 0 else None


def read_nfo(path: Path) -> dict:
    """Fields from a Kodi-style .nfo: <episodedetails> or <movie>. Empty dict if unreadable."""
    try:
        root = _xml_root(path)
    except (OSError, ET.ParseError, ValueError):
        return {}
    if root is None or root.tag not in ("episodedetails", "movie", "musicvideo"):
        return {}

    def text(tag):
        el = root.find(tag)
        return (el.text or "").strip() if el is not None and el.text else ""

    out: dict = {}
    if root.tag == "episodedetails":
        out["sub_title"] = text("title")
        out["title"] = text("showtitle")
        out["season"], out["episode"] = _int(text("season")), _int(text("episode"))
    else:
        out["title"] = text("title")
        out["year"] = _int(text("year")) or _int(text("premiered")[:4])
    out["description"] = text("plot") or text("outline")
    return {k: v for k, v in out.items() if v not in ("", None)}


def show_title(folder: Path) -> str:
    """<title> from tvshow.nfo in the channel folder, if there is one."""
    nfo = folder / "tvshow.nfo"
    try:
        root = _xml_root(nfo) if nfo.is_file() else None
        el = root.find("title") if root is not None else None
        if root is not None and root.tag == "tvshow" and el is not None and el.text:
            return el.text.strip()
    except (OSError, ET.ParseError, ValueError):
        pass
    return ""


def read_strm(path: Path) -> str | None:
    """The http(s) address in a .strm file, or None. Other schemes are refused."""
    try:
        if path.stat().st_size > MAX_STRM_BYTES:
            return None
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                return line if re.match(r"^https?://[^\s]+$", line, re.I) else None
    except OSError:
        return None
    return None


def _is_extra(rel_parts, stem: str) -> bool:
    if any(p.lower() in EXTRA_DIRS for p in rel_parts[:-1]):
        return True
    return bool(EXTRA_SUFFIX.search(stem))


def scan(folder, play_strm: bool = True, limit: int = 20000):
    """Entries for every playable file under folder, in no particular order.

    Raises FolderError when the folder cannot be read at all.
    """
    root = Path(folder)
    if not root.is_dir():
        raise FolderError(f"{root} is not a folder this container can see "
                          "(is the media folder mapped into the Dispatcharr container?)")
    try:
        next(os.scandir(root), None)
    except OSError as exc:
        raise FolderError(f"cannot read {root}: {exc.strerror or exc}") from exc
    show = show_title(root)
    out = []
    for dirpath, dirnames, filenames in os.walk(root, onerror=None, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames
                             if d.lower() not in EXTRA_DIRS and not d.startswith("."))
        for fn in sorted(filenames):
            p = Path(dirpath) / fn
            ext = p.suffix.lower()
            if ext not in VIDEO_EXT and not (ext == STRM_EXT and play_strm):
                continue
            if fn.startswith("."):
                continue
            rel = p.relative_to(root)
            if _is_extra(rel.parts, p.stem):
                continue
            if ext == STRM_EXT:
                url = read_strm(p)
                if not url:
                    continue
                kind, target = "url", url
            else:
                kind, target = "file", str(p)
            parent, grand = p.parent.name, p.parent.parent.name
            info = parse_name(p.stem, parent, grand)
            info.update(read_nfo(p.with_suffix(".nfo")))
            title = info.get("title") or show or p.stem
            if show and info.get("episode") is not None:
                title = show
            out.append(Entry(item_id=item_id(rel.as_posix()), path=target, kind=kind,
                             source_file=str(p), title=title,
                             sub_title=info.get("sub_title", ""),
                             description=info.get("description", ""),
                             season=info.get("season"), episode=info.get("episode"),
                             year=info.get("year")))
            if len(out) >= limit:
                return out
    return out


def _natural(text: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", text)]


def episode_order(entries):
    """Seasons in order (specials, season 0, last), episodes in order; anything without an
    episode number (movies) by title."""
    def k(e):
        season = e.season if e.season is not None else -1
        season = 10**6 if season == 0 else season
        return (season, e.episode if e.episode is not None else 10**6,
                _natural(e.title), _natural(e.source_file))
    return sorted(entries, key=k)


def shuffle_order(entries, seed: str):
    """A fixed shuffle: each item's place comes from its own id, so adding a file does not
    reshuffle the rest and the guide stays stable."""
    return sorted(entries, key=lambda e: hashlib.sha1(f"{seed}:{e.item_id}".encode()).hexdigest())
