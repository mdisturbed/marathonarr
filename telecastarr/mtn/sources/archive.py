"""The Internet Archive: videos whose license field is a public domain mark, CC0 or a Creative
Commons license. The label is the uploader's own claim; archive.org does not check it.

Search uses advancedsearch.php. The newer scrape API was tried first and, in December 2026,
returned an earlier search's results for a new search with the same sort order.
"""
from __future__ import annotations

import re
import urllib.parse

from . import folder
from .web import SourceError, credit_line, license_of, media_url, plain, seconds_of, year_of

LABEL = "the Internet Archive"
BASE = "https://archive.org"
HOSTS = ("archive.org",)
POOL = 200                              # the most-viewed matches a channel picks from
PAUSE = 1.0
HINT = " (upper and lower case matter in collection names, as in collection:Film_Noir)"
SEARCH_AGE, RECORD_AGE = 20 * 3600, 7 * 86400
LICENSED = "licenseurl:(*publicdomain* OR *creativecommons.org*)"
IDENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,150}$")

# Best first. The first group is MP4s that nearly always play as they are: archive.org's own
# "h.264" copies and uploaded MP4s. The "512Kb" copies are small.
FORMATS = (("h.264", 0), ("h.264 ia", 0), ("h.264 hd", 0), ("mpeg4", 0), ("hires mpeg4", 1),
           ("matroska", 2), ("quicktime", 3), ("512kb mpeg4", 4), ("mpeg2", 5), ("mpeg1", 5),
           ("webm", 6), ("ogg video", 7), ("cinepack", 8), ("divx", 8))
RANK = dict(FORMATS)


def query(search: str, years=None) -> str:
    text = search.strip()
    m = re.match(r"^https?://(?:www\.)?archive\.org/details/([^/?#\s]+)", text)
    if m:                                             # a page address: that item or collection
        ident = urllib.parse.unquote(m.group(1))
        if not IDENT.match(ident):
            raise SourceError(f"'{text}' is not an archive.org item address")
        text = f"identifier:{ident} OR collection:{ident}"
    out = f"({text}) AND mediatype:movies AND {LICENSED}"
    if years:
        out += f" AND year:[{years[0]} TO {years[1]}]"
    return out


def _search(web, q: str, rows: int) -> dict:
    params = [("q", q), ("rows", str(rows)), ("page", "1"), ("output", "json"),
              ("sort[]", "downloads desc")]
    params += [("fl[]", f) for f in ("identifier", "title", "subject", "year", "licenseurl")]
    data = web.json(f"{BASE}/advancedsearch.php?{urllib.parse.urlencode(params)}", PAUSE)
    if data.get("error"):
        raise SourceError(f"archive.org did not understand the search: {plain(data['error'], 150)}")
    return data.get("response") or {}


def count(web, spec_target: str, filters) -> str:
    n = int(_search(web, query(spec_target, filters.years), 1).get("numFound") or 0)
    return f"{n:,} licensed video(s) found on {LABEL}{'' if n else HINT}"


def pool(web, spec_target: str, filters) -> list:
    q = query(spec_target, filters.years)

    def make():
        out = []
        for d in _search(web, q, POOL).get("docs") or []:
            ident = str(d.get("identifier") or "")
            if IDENT.match(ident) and license_of(d.get("licenseurl")):
                out.append({"id": ident, "text": f"{plain(d.get('title'))} {plain(d.get('subject'))}"})
        return out
    return web.cached("archive:q:" + q, SEARCH_AGE, make)


def _quality(rank: int, f: dict) -> tuple:
    """Sorts copies of one video, best first: format, then the tallest picture up to 1080 lines,
    then archive.org's own copy, which starts faster, over the uploaded file."""
    h = seconds_of(f.get("height"))
    return rank, h > 1080, -min(h, 1080), f.get("source") != "derivative", str(f["name"])


def _videos(files) -> list:
    """The best playable copy of each video in an item, in file name order."""
    groups: dict = {}
    for f in files or []:
        rank = RANK.get(str(f.get("format") or "").lower())
        if rank is None or str(f.get("private") or "").lower() == "true" or not f.get("name"):
            continue
        original = f.get("original") if f.get("source") == "derivative" else f["name"]
        if isinstance(original, (list, tuple)):
            original = original[0] if original else f["name"]
        # Copies in several formats that were uploaded side by side share a name.
        stem = re.sub(r"_512kb$", "", str(original or f["name"]).rsplit(".", 1)[0], flags=re.I).lower()
        groups.setdefault(stem, []).append((_quality(rank, f), f))
    best = [min(g, key=lambda t: t[0])[1] for g in groups.values()]
    return sorted(best, key=lambda f: folder._natural(str(f["name"])))


def _record(web, ident: str) -> dict:
    def make():
        data = web.json(f"{BASE}/metadata/{urllib.parse.quote(ident)}", PAUSE)
        md = data.get("metadata") or {}
        lic = license_of(md.get("licenseurl"))         # checked again on the item's own record
        if not md or data.get("is_dark") or not lic or \
                str(md.get("access-restricted-item") or "").lower() == "true":
            return {"videos": []}
        return {"title": plain(md.get("title"), 200) or ident, "license": md.get("licenseurl"),
                "creator": plain(md.get("creator") or md.get("director"), 120),
                "about": plain(md.get("description")), "subject": plain(md.get("subject"), 300),
                "year": year_of(md.get("year")) or year_of(md.get("date")) or year_of(md.get("title")),
                "videos": [{"name": f["name"], "length": seconds_of(f.get("length"))}
                           for f in _videos(data.get("files"))]}
    return web.cached("archive:item:" + ident, RECORD_AGE, make)


def expand(web, cand: dict) -> list:
    """[(Entry, seconds or 0)] for an item: one for a film, several for a set of episodes."""
    rec = _record(web, cand["id"])
    lic = license_of(rec.get("license"))
    if not lic:
        return []
    out, many = [], len(rec["videos"]) > 1
    credit = credit_line(lic, rec["creator"], f"{LABEL}, archive.org/details/{cand['id']}")
    for v in rec["videos"]:
        url = media_url(f"{BASE}/download/{cand['id']}/{urllib.parse.quote(v['name'])}", HOSTS)
        if not url:
            continue
        said = folder.parse_name(v["name"].rsplit("/", 1)[-1].rsplit(".", 1)[0]) if many else {}
        out.append((folder.Entry(
            item_id=folder.item_id(f"archive:{cand['id']}/{v['name']}"), path=url, kind="url",
            source_file=url, title=rec["title"],
            sub_title=(said.get("sub_title") or said.get("title") or "") if many else "",
            description=" ".join(t for t in (rec["about"], credit) if t),
            season=said.get("season"), episode=said.get("episode"),
            year=None if many else rec["year"], media="video" if many else "movie",
            tags=(rec["subject"],) if rec["subject"] else ()), v["length"]))
    return out
