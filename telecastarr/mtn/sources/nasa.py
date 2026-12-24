"""NASA's Image and Video Library. NASA's own media is generally not under copyright in the
United States, but the library has no rights field and some videos carry other people's music or
footage. Those are marked only in their text, usually as "courtesy of", so any video whose text
mentions copyright, a courtesy credit, music or licensed material is left out.
"""
from __future__ import annotations

import re
import urllib.parse

from . import folder
from .web import SourceError, media_url, plain, year_of

LABEL = "NASA"
API = "https://images-api.nasa.gov"
HOSTS = ("images-assets.nasa.gov",)
PAGES, PAGE_SIZE = 2, 100
PAUSE = 0.5
SEARCH_AGE, RECORD_AGE = 20 * 3600, 7 * 86400
OTHERS = re.compile(r"copyright|\u00a9|\(c\)|courtes|\bmusic\b|\bsongs?\b|all rights reserved|licen[sc]ed|"
                    r"with permission|getty|shutterstock|\bistock|\bpond5\b|associated press|\breuters\b",
                    re.I)
SILENT = re.compile(r"\b(?:no|without) music\b", re.I)
SIZES = ("~large.mp4", "~orig.mp4", "~medium.mp4", "~small.mp4", "~mobile.mp4")


def third_party(data: dict) -> bool:
    """True when the item's own text points at someone else's material."""
    text = " ".join(plain(data.get(k), 20000) for k in ("title", "description", "description_508", "keywords",
                                                       "photographer", "secondary_creator"))
    return bool(OTHERS.search(SILENT.sub(" ", text)))


def _url(search: str, years, page: int, size: int) -> str:
    params = {"q": search.strip(), "media_type": "video", "page": page, "page_size": size}
    if years:
        params.update(year_start=years[0], year_end=years[1])
    return f"{API}/search?{urllib.parse.urlencode(params)}"


def count(web, spec_target: str, filters) -> str:
    col = web.json(_url(spec_target, filters.years, 1, 1), PAUSE).get("collection") or {}
    n = int((col.get("metadata") or {}).get("total_hits") or 0)
    return f"{n:,} video(s) found at {LABEL}, before leaving out any with other people's material"


def pool(web, spec_target: str, filters) -> list:
    def make():
        out = []
        for page in range(1, PAGES + 1):
            col = web.json(_url(spec_target, filters.years, page, PAGE_SIZE), PAUSE).get("collection") or {}
            items = col.get("items") or []
            for it in items:
                d = (it.get("data") or [{}])[0]
                if d.get("media_type") != "video" or not d.get("nasa_id") or third_party(d):
                    continue
                out.append({"id": str(d["nasa_id"]), "title": plain(d.get("title"), 200),
                            "about": plain(d.get("description") or d.get("description_508")),
                            "center": plain(d.get("center"), 40), "year": year_of(d.get("date_created")),
                            "text": f"{plain(d.get('title'))} {plain(d.get('keywords'))}"})
            if len(items) < PAGE_SIZE:
                break
        return out
    return web.cached(f"nasa:q:{spec_target.strip().lower()}:{filters.years}", SEARCH_AGE, make)


def pick(hrefs) -> str | None:
    """The 1080p copy if there is one, else the original, else the next size down."""
    for size in SIZES:
        for h in hrefs:
            if str(h).lower().endswith(size):
                # The library writes these addresses with plain spaces in them.
                return media_url(urllib.parse.quote(str(h), safe=":/%~"), HOSTS)
    return None


def expand(web, cand: dict) -> list:
    def make():
        data = web.json(f"{API}/asset/{urllib.parse.quote(cand['id'], safe='')}", PAUSE)
        return {"url": pick([i.get("href") for i in (data.get("collection") or {}).get("items") or []]) or ""}
    try:
        url = web.cached("nasa:item:" + cand["id"], RECORD_AGE, make)["url"]
    except SourceError as exc:
        if "answered 404" in str(exc):
            return []
        raise
    if not url:
        return []
    credit = f"Credit: NASA{'/' + cand['center'] if cand['center'] else ''}. From images.nasa.gov."
    when = f"{cand['year']}. " if cand["year"] else ""
    return [(folder.Entry(item_id=folder.item_id("nasa:" + cand["id"]), path=url, kind="url",
                          source_file=url, title=cand["title"] or cand["id"], media="video",
                          description=f"{when}{cand['about']} {credit}".strip()), 0.0)]
