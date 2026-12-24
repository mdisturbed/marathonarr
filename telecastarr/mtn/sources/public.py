"""Picks each public domain channel's items for the day.

A search can match thousands of videos, so a channel holds a set of them (20 by default, more
when they are short) and swaps a few every day. The same day always gives the same set, so a
rescan changes nothing and asks the sites nothing new.
"""
from __future__ import annotations

import re
from dataclasses import replace

from ..rules import has_word
from . import archive, loc, nasa, openimages
from .web import SourceError

SOURCES = {"archive": archive, "nasa": nasa, "openimages": openimages, "loc": loc}
FILL_HOURS = 6.0                        # short clips: go past the item count until this long
MOST = 100                              # videos on a channel, unless its own 'items' asks for more
GUESS = 300.0                           # seconds, for a video whose run time isn't known yet
WHOLE = 6                               # an item with more videos than this is a set of episodes
PART = 3                                # that many episodes of a set at a time


def label(source: str) -> str:
    return SOURCES[source].LABEL


def hint(source: str) -> str:
    return getattr(SOURCES[source], "HINT", "")


def _passes(text: str, filters) -> bool:
    if filters.words and not has_word(text, filters.words):
        return False
    return not has_word(text, filters.not_words)


def count(web, spec) -> str:
    """One request: what the search finds, for Preview."""
    return SOURCES[spec.source].count(web, spec.target, spec.rule.filters)


def _first_day(web, spec, sig: str, today) -> int:
    key = f"start:{spec.key}:{sig}"
    day = web.cache.get(key, 10 ** 10, web.now())
    if day is None:
        day = today.toordinal()
        web.cache.put(key, day, web.now())
    return day


def entries(web, spec, sig: str, wanted: int, today) -> list:
    """Entries for a public domain channel today. Raises SourceError when the source can't be
    read, so the channel keeps what it had."""
    src, filters = SOURCES[spec.source], spec.rule.filters
    cands = [c for c in src.pool(web, spec.target, filters) if _passes(c["text"], filters)]
    if not cands:
        return []
    days = max(0, today.toordinal() - _first_day(web, spec, sig, today))
    start = days * max(1, wanted // 5) % len(cands)
    line = cands[start:] + cands[:start]
    most, out, seen = max(MOST, wanted), [], set()
    total, failures, first_problem = 0.0, 0, None

    def full():
        return len(out) >= most or (len(out) >= wanted and total >= FILL_HOURS * 3600)

    sets = []                                            # (videos, number of parts) still to give
    for c in line:
        if full():
            break
        try:
            got = [g for g in src.expand(web, c) if _passes(
                f"{c['text']} {g[0].title} {g[0].sub_title} {g[0].description}", _only_not(filters))]
            failures = 0
        except SourceError as exc:
            failures += 1
            first_problem = first_problem or exc
            if failures >= 3:                            # the site is down, not one odd item
                raise SourceError(str(first_problem)) from exc
            continue
        part = got
        if len(got) > WHOLE:
            n = -(-len(got) // PART)
            sets.append((got, n))
            k = days % n
            part = got[k * PART:(k + 1) * PART]
        for e, secs in part:
            if e.item_id not in seen:
                seen.add(e.item_id)
                out.append(e)
                total += secs or GUESS
    turn = 1                                             # few matches: more of each set of episodes
    while not full() and any(turn < n for _, n in sets):
        for got, n in sets:
            if full() or turn >= n:
                continue
            k = (days + turn) % n
            for e, secs in got[k * PART:(k + 1) * PART]:
                if e.item_id not in seen:
                    seen.add(e.item_id)
                    out.append(e)
                    total += secs or GUESS
        turn += 1
    if not out and first_problem:
        raise SourceError(str(first_problem))
    return out


def _only_not(filters):
    return replace(filters, words=())


def check_target(source: str, text: str) -> str | None:
    """What is wrong with the words after 'archive:' and so on, or None."""
    if source == "archive" and not text.strip():
        return "archive: needs a search, such as archive: collection:feature_films"
    if source == "nasa" and not text.strip():
        return "nasa: needs a search, such as nasa: apollo"
    if source == "openimages" and openimages.set_for(text) is None:
        return (f"openimages: '{text}' is not one of its sets; use newsreels, nature, "
                f"{', '.join(sorted(openimages.SETS))}. Add 'match' to pick by word")
    if re.search(r"[\x00-\x1f]", text):
        return "the search holds characters that can't be used"
    return None
