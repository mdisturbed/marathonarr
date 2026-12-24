"""Channel logos looked up on TVmaze (https://www.tvmaze.com/api), which needs no account.

TVmaze's data is CC BY-SA; the README credits it. Dispatcharr only shows local logo files
from its own /data/logos folder, which a plugin may not write to, so a logo is always a web
address that Dispatcharr fetches and caches itself.
"""
from __future__ import annotations

import json
import urllib.parse

API = "https://api.tvmaze.com"
IMAGE_HOSTS = ("static.tvmaze.com",)
RETRY_DAYS = 7                       # a show TVmaze didn't know is asked about again after this


def _get(fetch, path: str):
    """TVmaze's answer, or None when it has nothing. A network error goes up to the caller,
    so an unreachable TVmaze is tried again at the next scan rather than taken as a no."""
    return fetch(API + path)


def find_show(fetch, title: str, ids: dict):
    """The TVmaze show for a title, using the ids from tvshow.nfo first when there are any."""
    if ids.get("tvmaze") and str(ids["tvmaze"]).isdigit():
        show = _get(fetch, f"/shows/{ids['tvmaze']}")
        if show:
            return show
    for key, param in (("tvdb", "thetvdb"), ("imdb", "imdb")):
        if ids.get(key):
            show = _get(fetch, f"/lookup/shows?{param}={urllib.parse.quote(str(ids[key]))}")
            if show:
                return show
    if title:
        return _get(fetch, "/singlesearch/shows?q=" + urllib.parse.quote(title))
    return None


def _ok(url) -> bool:
    try:
        p = urllib.parse.urlsplit(url or "")
    except ValueError:
        return False
    return p.scheme == "https" and p.hostname in IMAGE_HOSTS


def pick_image(images, show) -> str | None:
    """The show's title art: TVmaze's "typography" image if it has one, else its wide banner
    (the title on a strip), else its main poster. The medium size is taken where there is one,
    because Dispatcharr refuses logos over 5 MB."""
    def url(img):
        res = (img or {}).get("resolutions") or {}
        return ((res.get("medium") or res.get("original") or {}).get("url"))
    images = images if isinstance(images, list) else []

    def of(kind):
        return ([i for i in images if i.get("type") == kind and i.get("main")] +
                [i for i in images if i.get("type") == kind and not i.get("main")])
    order = of("typography") + of("banner") + [i for i in of("poster") if i.get("main")]
    for img in order:
        if _ok(url(img)):
            return url(img)
    fallback = ((show or {}).get("image") or {}).get("medium") or ((show or {}).get("image") or {}).get("original")
    return fallback if _ok(fallback) else None


def lookup(fetch, title: str, ids: dict):
    """(image address or None, what happened) for a show."""
    show = find_show(fetch, title, ids)
    if not show or not show.get("id"):
        return None, f"TVmaze doesn't know a show called '{title}'"
    images = _get(fetch, f"/shows/{show['id']}/images")
    img = pick_image(images, show)
    if not img:
        return None, f"TVmaze has no picture for {show.get('name') or title}"
    return img, f"from TVmaze ({show.get('name') or title})"


def make_fetch(user_agent: str, timeout: float = 10.0):
    """A JSON getter for TVmaze. Imported lazily so Dispatcharr's capability check sees it."""
    import urllib.error
    import urllib.request

    def fetch(url: str):
        req = urllib.request.Request(url, headers={"User-Agent": user_agent,
                                                   "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return json.loads(resp.read(2_000_000).decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                return None
            raise
    return fetch
