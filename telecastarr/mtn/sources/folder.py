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
    media: str = "video"                       # "movie", "episode" or "video" (unknown)
    genres: tuple = ()
    rating: str = ""                           # as written, e.g. "Rated PG-13", "US:TV-PG"
    collection: str = ""                       # movie set, e.g. "Rocky Collection"
    actors: tuple = ()
    directors: tuple = ()
    tags: tuple = ()
    month_day: tuple | None = None             # (month, day) of release or air date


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
    hostile .nfo cannot expand entities; nothing is fetched from outside. A file holding more
    than one root element (older Kodi multi-episode files) yields its first one."""
    if path.stat().st_size > MAX_NFO_BYTES:
        return None
    with open(path, "rb") as fh:
        raw = fh.read()
    if b"<!DOCTYPE" in raw.upper() or b"<!ENTITY" in raw.upper():
        return None
    end = raw.rfind(b">")             # some writers add a URL line after the XML
    if end < 0:
        return None
    raw = raw[:end + 1]
    try:
        return ET.fromstring(raw)
    except ET.ParseError:
        body = re.sub(rb"^\s*<\?xml[^>]*\?>", b"", raw)
        wrapped = ET.fromstring(b"<nfos>" + body + b"</nfos>")
        return wrapped[0] if len(wrapped) else None


def _texts(root, tag) -> tuple:
    out = []
    for el in root.findall(tag):
        if el.text and el.text.strip() and el.text.strip() not in out:
            out.append(el.text.strip())
    return tuple(out)


def _date(text: str):
    """(year, month, day) from 'yyyy-mm-dd', or (year, None, None), or None."""
    m = re.match(r"^\s*(\d{4})(?:-(\d{1,2})-(\d{1,2}))?", text or "")
    if not m:
        return None
    return int(m.group(1)), (int(m.group(2)) if m.group(2) else None), (int(m.group(3)) if m.group(3) else None)


def _common(root) -> dict:
    """Fields Kodi, Emby and Jellyfin write the same way in movie, episode and show files."""
    out: dict = {}
    text = lambda t: (root.findtext(t) or "").strip()
    out["genres"] = _texts(root, "genre")
    out["tags"] = _texts(root, "tag")
    out["directors"] = _texts(root, "director")
    out["actors"] = tuple(n for n in (_texts(root, "actor/name")) if n)
    out["rating"] = text("mpaa")
    st = root.find("set")
    if st is not None:                        # <set><name>X</name></set>, or older <set>X</set>
        out["collection"] = (st.findtext("name") or st.text or "").strip()
    out["description"] = text("plot") or text("outline")
    return out


def read_nfo(path: Path) -> dict:
    """Fields from a Kodi-style .nfo: <episodedetails>, <movie> or <musicvideo>. Empty if unreadable."""
    try:
        root = _xml_root(path)
    except (OSError, ET.ParseError, ValueError):
        return {}
    if root is None or root.tag not in ("episodedetails", "movie", "musicvideo"):
        return {}
    text = lambda t: (root.findtext(t) or "").strip()
    out = _common(root)
    if root.tag == "episodedetails":
        out["media"] = "episode"
        out["sub_title"] = text("title")
        out["title"] = text("showtitle")
        out["season"], out["episode"] = _int(text("season")), _int(text("episode"))
        when = _date(text("aired")) or _date(text("premiered"))
    else:
        out["media"] = "movie" if root.tag == "movie" else "video"
        out["title"] = text("title")
        # <year> is deprecated in Kodi 20 in favour of <premiered>; read both.
        when = _date(text("premiered")) or _date(text("year")) or _date(text("releasedate"))
    if when:
        out["year"] = when[0]
        if when[1] and when[2]:
            out["month_day"] = (when[1], when[2])
    return {k: v for k, v in out.items() if v not in ("", None, ())}


def read_show_nfo(path: Path) -> dict:
    """Show-level fields from tvshow.nfo. Episodes take genre and rating from here, as Kodi does."""
    try:
        root = _xml_root(path)
    except (OSError, ET.ParseError, ValueError):
        return {}
    if root is None or root.tag != "tvshow":
        return {}
    out = _common(root)
    out["title"] = (root.findtext("title") or "").strip()
    when = _date((root.findtext("premiered") or "").strip()) or _date((root.findtext("year") or "").strip())
    if when:
        out["show_year"] = when[0]
    out.pop("collection", None)
    ids = {}
    for u in root.findall("uniqueid"):                    # Kodi and Jellyfin
        kind, val = (u.get("type") or "").lower(), (u.text or "").strip()
        if kind and val:
            ids[kind] = val
    for tag, kind in (("tvdbid", "tvdb"), ("imdb_id", "imdb"), ("imdbid", "imdb"),
                      ("tvmazeid", "tvmaze")):            # Emby and older files
        val = (root.findtext(tag) or "").strip()
        if val and kind not in ids:
            ids[kind] = val
    out["ids"] = {k: v for k, v in ids.items() if k in ("tvdb", "imdb", "tvmaze")}
    return {k: v for k, v in out.items() if v not in ("", None, (), {})}


def show_title(folder: Path) -> str:
    """<title> from tvshow.nfo in a folder, if there is one."""
    nfo = folder / "tvshow.nfo"
    return read_show_nfo(nfo).get("title", "") if nfo.is_file() else ""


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


def _find_show(directory: Path, root: Path, cache: dict) -> dict:
    """Show fields from the nearest tvshow.nfo at or above directory, no higher than root."""
    d = directory
    chain = []
    while True:
        if d in cache:
            found = cache[d]
            break
        chain.append(d)
        nfo = d / "tvshow.nfo"
        if nfo.is_file():
            found = read_show_nfo(nfo)
            break
        if d == root or d.parent == d:
            found = {}
            break
        d = d.parent
    for c in chain:
        cache[c] = found
    return found


def _movie_nfo(p: Path, siblings: int) -> dict:
    """<video>.nfo, or movie.nfo when the folder holds a single video, as Jellyfin writes it."""
    own = read_nfo(p.with_suffix(".nfo"))
    if own or siblings != 1:
        return own
    return read_nfo(p.parent / "movie.nfo")


def scan(folder, play_strm: bool = True, limit: int = 20000, id_prefix: str = ""):
    """Entries for every playable file under folder, in no particular order.

    id_prefix keeps item ids unique when several library folders are scanned together.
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
    shows: dict = {}
    out = []
    for dirpath, dirnames, filenames in os.walk(root, onerror=None, followlinks=False):
        dirnames[:] = sorted(d for d in dirnames
                             if d.lower() not in EXTRA_DIRS and not d.startswith("."))
        here = Path(dirpath)
        videos = [fn for fn in sorted(filenames) if not fn.startswith(".")
                  and (Path(fn).suffix.lower() in VIDEO_EXT or (Path(fn).suffix.lower() == STRM_EXT and play_strm))
                  and not _is_extra((fn,), Path(fn).stem)]
        for fn in videos:
            p = here / fn
            rel = p.relative_to(root)
            if _is_extra(rel.parts, p.stem):
                continue
            if p.suffix.lower() == STRM_EXT:
                url = read_strm(p)
                if not url:
                    continue
                kind, target = "url", url
            else:
                kind, target = "file", str(p)
            info = parse_name(p.stem, p.parent.name, p.parent.parent.name)
            info.update(_movie_nfo(p, len(videos)))
            show = _find_show(p.parent, root, shows)
            is_episode = info.get("episode") is not None or info.get("media") == "episode"
            if is_episode and show:
                info["title"] = show.get("title") or info.get("title")
                for k in ("genres", "rating", "tags", "actors"):
                    if not info.get(k) and show.get(k):
                        info[k] = show[k]
                if not info.get("year") and show.get("show_year"):
                    info["year"] = show["show_year"]
            media = info.get("media") or ("episode" if is_episode else "movie" if info.get("year") else "video")
            if media == "video" and is_episode:
                media = "episode"
            out.append(Entry(item_id=item_id(id_prefix + rel.as_posix()), path=target, kind=kind,
                             source_file=str(p), title=info.get("title") or p.stem,
                             sub_title=info.get("sub_title", ""),
                             description=info.get("description", ""),
                             season=info.get("season"), episode=info.get("episode"),
                             year=info.get("year"), media=media,
                             genres=tuple(info.get("genres") or ()), rating=info.get("rating", ""),
                             collection=info.get("collection", ""),
                             actors=tuple(info.get("actors") or ()),
                             directors=tuple(info.get("directors") or ()),
                             tags=tuple(info.get("tags") or ()), month_day=info.get("month_day")))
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


def year_order(entries):
    """Oldest first; items without a year go last. Episodes of one show stay in order."""
    def k(e):
        return (e.year or 10**4, _natural(e.title), e.season if e.season is not None else -1,
                e.episode if e.episode is not None else 10**6, _natural(e.source_file))
    return sorted(entries, key=k)


def title_order(entries):
    """A to Z by title; episodes of one show stay in order."""
    def k(e):
        return (_natural(e.title), e.season if e.season is not None else -1,
                e.episode if e.episode is not None else 10**6, _natural(e.source_file))
    return sorted(entries, key=k)


def listed_order(entries, listed):
    """In the order of an 'in' list: each file or folder where it was written, and inside a
    folder its episodes in order (movies by title)."""
    def place(e):
        for n, d in enumerate(listed):
            if e.source_file == d or e.source_file.startswith(d + "/"):
                return n
        return len(listed)
    ranked = {id(e): n for n, e in enumerate(episode_order(entries))}
    return sorted(entries, key=lambda e: (place(e), ranked[id(e)]))


def order_entries(entries, order: str, seed: str, listed=()):
    """Play order for a channel. In episode order a channel with several shows lets the shows
    take turns: every show's first episode, then every show's second, and so on."""
    if order == "listed" and listed:
        return listed_order(entries, listed)
    if order == "shuffle":
        return shuffle_order(entries, seed)
    if order == "year":
        return year_order(entries)
    if order == "title":
        return title_order(entries)
    return episode_order(entries)
