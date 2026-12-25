"""What the public domain sources share: a polite web client, a cache on disk, and the license
filter. The filter has no setting: every item goes through it.
"""
from __future__ import annotations

import html
import json
import os
import re
import time
import urllib.parse
from pathlib import Path

MAX_BYTES = 25_000_000
LONGEST_WAIT = 30.0                 # seconds; a longer Retry-After ends the scan instead
BLOCK_SECONDS = 3600                # after a "too many requests", leave the site alone this long
STALE_DAYS = 14                     # an old answer is used this long when a site is down


class SourceError(Exception):
    """A source could not be read; the channel keeps what it had."""


# -- license filter -------------------------------------------------------------------------

_CC = re.compile(r"^https?://(?:www\.)?creativecommons\.org/(?:"
                 r"(?P<pd>publicdomain/mark/[\d.]+|licenses/publicdomain)|"
                 r"(?P<zero>publicdomain/zero/[\d.]+)|"
                 r"licenses/(?P<by>by(?:-nc)?(?:-nd|-sa)?|by-nd-nc)/(?P<ver>[\d.]+)(?:/[a-z]{2,6})?"
                 r")/?(?:deed(?:\.[a-z_-]+)?|legalcode)?/?$", re.I)


def license_of(url) -> tuple | None:
    """(name, needs a credit) for a public domain mark, CC0 or Creative Commons license
    address; None for anything else, which must not play."""
    if isinstance(url, (list, tuple)):               # several licenses: every one must qualify
        got = [license_of(u) for u in url]
        if not got or None in got:
            return None
        return next((g for g in got if g[1]), got[0])
    m = _CC.match(str(url or "").strip())
    if not m:
        return None
    if m.group("pd"):
        return "Public domain", False
    if m.group("zero"):
        return "CC0 (public domain dedication)", False
    return f"CC {m.group('by').upper()} {m.group('ver')}", True


def credit_line(lic: tuple, creator: str, where: str) -> str:
    """The line under each item's description in the guide."""
    name, credit = lic
    who = f"{creator}. " if credit and creator else ""
    return f"{who}{name}. From {where}."


# -- text -----------------------------------------------------------------------------------

def plain(value, limit: int = 600) -> str:
    """One line of plain text from a field that may be a list or hold HTML."""
    if isinstance(value, (list, tuple)):
        value = " ".join(str(v) for v in value if v)
    text = re.sub(r"<(script|style)\b.*?</\1>", " ", str(value or ""), flags=re.I | re.S)
    text = html.unescape(re.sub(r"<[^>]+>", " ", text))
    text = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", text)).strip()
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0].rstrip(" ,.;:") + "..."
    return text


def year_of(value) -> int | None:
    m = re.search(r"(?<!\d)(1[89]\d{2}|20\d{2})(?!\d)", plain(value, 100))
    return int(m.group(1)) if m else None


def seconds_of(value) -> float:
    """Seconds from '3117.52', '1:17:26', '11:03' or 'PT1H6M52S'; 0 when unknown."""
    text = str(value or "").strip()
    m = re.fullmatch(r"P(?:(\d+)D)?T(?:(\d+)H)?(?:(\d+)M)?(?:([\d.]+)S)?", text)
    if m:
        d, h, mi, s = (float(g or 0) for g in m.groups())
        return d * 86400 + h * 3600 + mi * 60 + s
    try:
        out = 0.0
        for part in text.split(":"):
            out = out * 60 + float(part)
        return out if out > 0 else 0.0
    except ValueError:
        return 0.0


def media_url(url: str, hosts) -> str | None:
    """A video address made safe to hand to ffmpeg: https, on one of the source's own hosts,
    with spaces and other odd characters encoded. None for anything else."""
    try:
        p = urllib.parse.urlsplit(str(url or "").strip())
    except ValueError:
        return None
    if p.scheme not in ("http", "https") or p.hostname not in hosts or p.username or p.port:
        return None
    path = urllib.parse.quote(urllib.parse.unquote(p.path), safe="/~()!*',;:@&=+$")
    return f"https://{p.hostname}{path}"


# -- cache ----------------------------------------------------------------------------------

class Cache:
    """Answers kept on disk, so a rescan or a restart asks a site nothing it already said.
    With path None it lives in memory only (Preview, which changes nothing)."""

    def __init__(self, path, read_only: bool = False):
        self.path, self.read_only = Path(path) if path else None, read_only
        self._data, self._dirty = {}, False
        if self.path:
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict) and raw.get("version") == 1:
                    self._data = dict(raw.get("entries") or {})
            except (OSError, ValueError):
                self._data = {}

    def get(self, key: str, max_age: float, now: float):
        hit = self._data.get(key)
        if not isinstance(hit, dict) or not 0 <= now - hit.get("at", 0) <= max_age:
            return None
        hit["used"] = now
        return hit.get("value")

    def put(self, key: str, value, now: float) -> None:
        self._data[key] = {"at": now, "used": now, "value": value}
        self._dirty = True

    def save(self, now: float, keep_days: float = 30) -> None:
        if self.read_only or not self.path or not self._dirty:
            return
        old = [k for k, v in self._data.items() if now - v.get("used", v.get("at", 0)) > keep_days * 86400]
        for k in old:
            del self._data[k]
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".saving")
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump({"version": 1, "entries": self._data}, fh)
        os.replace(tmp, self.path)
        self._dirty = False


# -- client ---------------------------------------------------------------------------------

def open_url(url: str, user_agent: str, timeout: float):
    """(status, headers, body) of one GET. urllib is imported here, as in logos.py."""
    import urllib.error
    import urllib.request
    req = urllib.request.Request(url, headers={"User-Agent": user_agent, "Accept": "*/*"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise SourceError("the answer was too large")
            return resp.status, dict(resp.headers.items()), body
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers.items()) if exc.headers else {}, b""


class Web:
    """Gets pages from the public domain sites: one request at a time with a pause between
    them, a retry when a site is briefly busy, and an hour's rest after "too many requests"."""

    def __init__(self, cache: Cache, user_agent: str, opener=open_url, clock=time.time,
                 sleep=time.sleep, timeout: float = 30.0, tries: int = 3):
        self.cache, self.user_agent = cache, user_agent
        self._open, self._clock, self._sleep = opener, clock, sleep
        self.timeout, self.tries = timeout, tries
        self._last: dict = {}
        self.requests = 0

    def now(self) -> float:
        return self._clock()

    def get(self, url: str, pause: float = 1.0) -> bytes:
        host = urllib.parse.urlsplit(url).hostname or ""
        if self.cache.get("blocked:" + host, BLOCK_SECONDS, self.now()):
            raise SourceError(f"{host} asked for fewer requests; trying again within the hour")
        problem = "no answer"
        for attempt in range(self.tries):
            wait = self._last.get(host, 0) + pause - self.now()
            if 0 < wait <= pause:
                self._sleep(wait)
            self.requests += 1
            try:
                status, headers, body = self._open(url, self.user_agent, self.timeout)
            except SourceError as exc:
                raise SourceError(f"{host}: {exc}") from exc
            except Exception as exc:                     # DNS, TLS, time-outs, resets
                status, headers, body = 0, {}, b""
                problem = str(getattr(exc, "reason", "") or exc)[:120] or type(exc).__name__
            self._last[host] = self.now()
            if status == 200:
                return body
            if status == 429:
                self.cache.put("blocked:" + host, True, self.now())
                raise SourceError(f"{host} asked for fewer requests; trying again within the hour")
            if status and status < 500:
                raise SourceError(f"{host} answered {status}")
            if status:
                problem = f"it answered {status}"
            if attempt + 1 < self.tries:
                delay = 2.0 * 2 ** attempt
                after = next((v for k, v in headers.items() if k.lower() == "retry-after"), "")
                if after.strip().isdigit():
                    delay = float(after)
                if delay > LONGEST_WAIT:
                    break
                self._sleep(delay)
        raise SourceError(f"{host} could not be reached ({problem})")

    def json(self, url: str, pause: float = 1.0):
        body = self.get(url, pause)
        try:
            return json.loads(body.decode("utf-8", "replace"))
        except ValueError as exc:                        # an error or "are you human" page
            host = urllib.parse.urlsplit(url).hostname
            raise SourceError(f"{host} sent a web page instead of data (it may be busy)") from exc

    def cached(self, key: str, max_age: float, make):
        """make()'s value, kept for max_age seconds. When the site can't be read, the last
        answer is used for up to two weeks."""
        now = self.now()
        got = self.cache.get(key, max_age, now)
        if got is not None:
            return got
        try:
            got = make()
        except SourceError:
            old = self.cache.get(key, STALE_DAYS * 86400, now)
            if old is not None:
                return old
            raise
        self.cache.put(key, got, self.now())
        return got
