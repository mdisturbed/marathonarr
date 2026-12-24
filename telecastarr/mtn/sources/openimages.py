"""Open Images (openbeelden.nl), run by the Netherlands Institute for Sound & Vision: Dutch
newsreels, nature films and shorts, each with its own license address.

Its OAI-PMH interface lists records but can't search, so a set's records are read once (75
requests for the newsreels) into a small index on disk; after that only changes are asked for,
once a week, as the site's API page requests.
"""
from __future__ import annotations

import re
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

from . import folder
from .web import SourceError, credit_line, license_of, media_url, plain, seconds_of, year_of

LABEL = "Open Images"
OAI = "https://www.openbeelden.nl/feeds/oai/"
HOSTS = ("www.openbeelden.nl",)
PAUSE = 2.0
CHANGES_AGE = 7 * 86400
TOKEN_LIFE = 50 * 60                    # the site's resumption tokens run out after an hour
MAX_PAGES = 200
SETS = {"beeldengeluid": "newsreels and films of Sound & Vision", "stichting_natuurbeelden": "nature",
        "eye": "Eye Filmmuseum", "vpro": "VPRO television", "europeanasport": "sport",
        "songfestival": "Eurovision newsreels", "euscreen": "EUscreen television",
        "yadvashem": "Yad Vashem", "nimk": "media art", "imagineic": "Imagine IC",
        "rotterdam": "Rotterdam", "celluloidremix": "Celluloid Remix",
        "uva_theaterwetenschap": "Dutch dance and theatre"}
NAMES = {"": "beeldengeluid", "newsreels": "beeldengeluid", "polygoon": "beeldengeluid",
         "nature": "stichting_natuurbeelden", "natuurbeelden": "stichting_natuurbeelden",
         "sport": "europeanasport"}
SPELLING = {"uva_theaterwetenschap": "UvA_Theaterwetenschap"}


def set_for(text: str) -> str | None:
    key = re.sub(r"\s+", "", text.lower())
    key = NAMES.get(key, key)
    return key if key in SETS else None


def _tag(el) -> str:
    return el.tag.rsplit("}", 1)[-1]


def parse_page(body: bytes):
    """(records, deleted ids, resumption token, total) from one ListRecords answer."""
    if b"<!DOCTYPE" in body[:2000].upper() or b"<!ENTITY" in body.upper():
        raise SourceError("openbeelden.nl sent a web page instead of data (it may be busy)")
    try:
        root = ET.fromstring(body)
    except ET.ParseError as exc:
        raise SourceError("openbeelden.nl sent an unreadable answer") from exc
    if _tag(root) != "OAI-PMH":                      # a "one moment" page can be well-formed too
        raise SourceError("openbeelden.nl sent a web page instead of data (it may be busy)")
    recs, gone, token, total = [], [], "", 0
    for el in root.iter():
        name = _tag(el)
        if name == "error" and el.get("code") not in (None, "noRecordsMatch"):
            raise SourceError(f"openbeelden.nl: {el.get('code')}")
        if name == "resumptionToken":
            token = (el.text or "").strip()
            total = int(el.get("completeListSize") or 0)
        if name != "record":
            continue
        head = next((c for c in el if _tag(c) == "header"), None)
        ident = next(((c.text or "").strip() for c in (head if head is not None else ())
                      if _tag(c) == "identifier"), "").rsplit(":", 1)[-1]
        if not ident.isdigit():
            continue
        if head.get("status") == "deleted":
            gone.append(ident)
            continue
        f: dict = {}
        media = []
        for c in el.iter():
            t, text = _tag(c), (c.text or "").strip()
            if t == "medium" and text:
                media.append(((c.get("format") or "").lower(), text))
            elif text:
                f.setdefault(t, []).append(text)
        rec = _slim(ident, f, media)
        (recs if rec else gone).append(rec or ident)
    return recs, gone, token, total


def _video(media) -> str | None:
    def rank(m):
        fmt, url = m
        ext = url.rsplit(".", 1)[-1].lower()
        return ({"mp4": 0, "webm": 1, "ogv": 2}[ext], {"hd": 0, "source": 1, "sd": 2}.get(fmt, 3))
    ok = [m for m in media if m[1].rsplit(".", 1)[-1].lower() in ("mp4", "webm", "ogv")]
    for m in sorted(ok, key=rank):
        url = media_url(urllib.parse.urljoin(OAI, m[1]), HOSTS)
        if url:
            return url
    return None


def _slim(ident: str, f: dict, media) -> dict | None:
    """What the index keeps of a record, or None when its license or files don't qualify."""
    lic, video = f.get("license"), _video(media)
    if not license_of(lic) or not video or "Moving Image" not in f.get("type", ["Moving Image"]):
        return None
    return {"id": ident, "title": plain(f.get("title", [""])[0], 200),
            "about": plain(f.get("description", [])[:1] + f.get("abstract", [])[:1], 400),
            "subject": plain(f.get("subject"), 200), "date": (f.get("date") or [""])[0][:10],
            "by": plain((f.get("attributionName") or f.get("creator") or [""])[0], 150),
            "license": lic[0] if len(lic) == 1 else lic, "video": video,
            "length": seconds_of((f.get("extent") or [""])[0])}


def _first(name: str, since: str = "") -> str:
    q = {"verb": "ListRecords", "metadataPrefix": "oai_oi", "set": SPELLING.get(name, name)}
    if since:
        q["from"] = since
    return OAI + "?" + urllib.parse.urlencode(q)


def _day(ts: float) -> str:
    # A day early, so nothing changed around midnight is missed.
    return (datetime.fromtimestamp(ts, timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%d")


def index(web, name: str) -> dict:
    """{record id: record} for a set, read or brought up to date as needed."""
    key, now = "openimages:" + name, web.now()
    have = web.cache.get(key, 10 ** 10, now) or {}
    recs, resume = dict(have.get("records") or {}), ""
    if have.get("complete"):
        if now - have.get("read", 0) < CHANGES_AGE:
            return recs
        url = _first(name, _day(have["read"]))
    else:
        if have.get("token") and now - have.get("read", 0) < TOKEN_LIFE:
            resume = have["token"]                       # carry on where the last scan stopped
        else:
            recs = {}
        url = OAI + "?" + urllib.parse.urlencode({"verb": "ListRecords", "resumptionToken": resume}) \
            if resume else _first(name)
    update, started = bool(have.get("complete")), have.get("read", now) if resume else now
    old = dict(have.get("records") or {})
    try:
        for _ in range(MAX_PAGES):
            new, gone, token, _total = parse_page(web.get(url, PAUSE))
            for i in gone:
                recs.pop(i, None)
            recs.update({r["id"]: r for r in new})
            if not token:
                web.cache.put(key, {"records": recs, "complete": True, "read": started}, web.now())
                return recs
            if not update:
                web.cache.put(key, {"records": recs, "complete": False, "token": token,
                                    "read": web.now()}, web.now())
            url = OAI + "?" + urllib.parse.urlencode({"verb": "ListRecords", "resumptionToken": token})
        raise SourceError("openbeelden.nl kept sending more pages than expected")
    except SourceError:
        if old and (update or len(old) > len(recs)):
            return old                                   # what was read before still plays
        if recs:
            return recs                                  # a part of the set; the next scan goes on
        raise


def pool(web, spec_target: str, filters) -> list:
    name = set_for(spec_target)
    out = []
    for r in index(web, name).values():
        y = year_of(r["date"])
        if filters.years and not (y and filters.years[0] <= y <= filters.years[1]):
            continue
        out.append(dict(r, text=f"{r['title']} {r['subject']} {r['about']}"))
    # A fixed mix, so a channel isn't one week's newsreels in a row.
    return sorted(out, key=lambda r: folder.item_id("openimages:" + r["id"]))


def count(web, spec_target: str, filters) -> str:
    name = set_for(spec_target)
    recs, _, _, total = parse_page(web.get(_first(name), PAUSE))
    return (f"{total or len(recs):,} video(s) in the {name} set of {LABEL}; the first scan reads the "
            f"whole list, which can take several minutes")


def expand(web, cand: dict) -> list:
    lic = license_of(cand.get("license"))
    if not lic:
        return []
    credit = credit_line(lic, cand["by"], f"{LABEL}, openbeelden.nl/media/{cand['id']}")
    return [(folder.Entry(item_id=folder.item_id("openimages:" + cand["id"]), path=cand["video"], kind="url",
                          source_file=cand["video"], title=cand["title"] or f"Open Images {cand['id']}",
                          sub_title=cand["date"][:4], media="video",
                          description=f"{cand['about']} {credit}".strip()), cand["length"])]
