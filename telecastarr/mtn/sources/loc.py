"""The Library of Congress: its "Selections from the National Film Registry" and nothing else.
The Library said of that collection, when it opened it in 2017, that all of its streaming films
are in the public domain; its other films carry only free-text rights notes. One request lists
every film with its video address. The site allows 20 requests a minute and blocks for an hour
after that, so the list is read once a day.
"""
from __future__ import annotations

from . import folder
from .web import SourceError, media_url, plain, year_of

LABEL = "the Library of Congress"
LIST = "https://www.loc.gov/collections/selections-from-the-national-film-registry/?fo=json&c=150"
COLLECTION = "selections from the national film registry"
HOSTS = ("tile.loc.gov",)
PAUSE = 6.0
LIST_AGE = 20 * 3600


def _films(web) -> list:
    def make():
        data = web.json(LIST, PAUSE)
        out = []
        for r in data.get("results") or []:
            if r.get("access_restricted") or COLLECTION not in [str(p).lower() for p in r.get("partof") or []]:
                continue
            url = str(r.get("id") or r.get("url") or "").rstrip("/")
            for n, res in enumerate(r.get("resources") or []):
                video = media_url(res.get("video"), HOSTS)
                if not video or res.get("download_restricted"):
                    continue
                out.append({"id": f"{url.rsplit('/', 1)[-1]}#{n}", "title": plain(r.get("title"), 200).strip("[]"),
                            "about": plain(r.get("description")), "year": year_of(r.get("date")),
                            "video": video, "length": float(res.get("duration") or 0),
                            "page": "loc.gov/item/" + url.rsplit("/", 1)[-1],
                            "text": " ".join(plain(r.get(k), 2000) for k in
                                             ("title", "subject", "contributor", "description", "date"))})
        if not out:
            raise SourceError("the Library of Congress list came back empty")
        return out
    return web.cached("loc:registry", LIST_AGE, make)


def pool(web, spec_target: str, filters) -> list:
    words = spec_target.lower().split()
    out = [f for f in _films(web) if all(w in f["text"].lower() for w in words)]
    if filters.years:
        a, b = filters.years
        out = [f for f in out if f["year"] and a <= f["year"] <= b]
    return out


def count(web, spec_target: str, filters) -> str:
    return f"{len(pool(web, spec_target, filters)):,} National Film Registry film(s) at {LABEL}"


def expand(web, cand: dict) -> list:
    credit = f"Public domain. From {LABEL}, National Film Registry, {cand['page']}."
    return [(folder.Entry(item_id=folder.item_id("loc:" + cand["id"]), path=cand["video"], kind="url",
                          source_file=cand["video"], title=cand["title"], year=cand["year"], media="movie",
                          description=f"{cand['about']} {credit}".strip()), cand["length"])]
