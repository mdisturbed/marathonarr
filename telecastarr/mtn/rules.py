"""Channel rules: what goes on a channel (filters), when it is on the air (dates), and how a
scheduled channel's day is laid out (blocks). Pure functions, no I/O.

Channel lines in settings, after 'Name =':
    /library/TV/Show                         a folder (version one)
    /library/Christmas; dates thanksgiving..12-31; order shuffle
    smart: decade 1980s; kind movies; order shuffle
    smart: genre Horror, Thriller; not genre Comedy
    smart: family; kind movies
    smart: collection Rocky; order year
    smart: actor Clint Eastwood
    smart: director John Hughes
    smart: match christmas; dates thanksgiving..01-01
    smart: genre Animation; hidden          (a pool for a schedule, with no channel of its own)
    archive: collection:Film_Noir; years 1940-1959
    nasa: apollo; items 40
    openimages: nature
    loc:
    schedule: Sat 07:00-12:00 Cartoons; daily 18:00-22:00 Sitcoms; daily 22:00-02:00 Movies; else Sitcoms
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

ORDERS = ("episodes", "shuffle", "year", "title", "listed")
# Public domain sources, by the names a channel line can use for them.
WEB_SOURCES = {"archive": "archive", "nasa": "nasa", "openimages": "openimages",
               "openbeelden": "openimages", "loc": "loc"}
MAX_ITEMS = 300
KINDS = {"movies": "movie", "movie": "movie", "shows": "episode", "episodes": "episode",
         "episode": "episode", "tv": "episode", "all": "", "any": ""}

# Ratings that suit a family profile. Ratings are matched after dropping a country prefix
# ("US:"), the word "Rated" and spaces, so "Rated PG", "US:PG" and "pg" all read as PG.
FAMILY_RATINGS = ("G", "PG", "TV-Y", "TV-Y7", "TV-Y7-FV", "TV-G", "TV-PG", "U", "UC")

DAYS = {"mon": 0, "tue": 1, "wed": 2, "thu": 3, "fri": 4, "sat": 5, "sun": 6}
DAY_GROUPS = {"daily": set(range(7)), "everyday": set(range(7)), "weekdays": {0, 1, 2, 3, 4},
              "weekends": {5, 6}, "weekend": {5, 6}}


class RuleError(ValueError):
    pass


@dataclass(frozen=True)
class Filters:
    media: str = ""                      # "movie", "episode" or "" for both
    years: tuple | None = None           # (first, last) inclusive
    genres: tuple = ()                   # any of these
    not_genres: tuple = ()
    ratings: tuple = ()                  # normalised ratings allowed
    collections: tuple = ()
    actors: tuple = ()
    directors: tuple = ()
    tags: tuple = ()
    words: tuple = ()                    # "match": any word in title, collection, tags, genres
    folders: tuple = ()                  # "in": only under these library folders
    # Left out of repr: a channel's saved signature holds repr(filters), and adding a field to it
    # would make every smart channel start its loop over after an update.
    not_words: tuple = field(default=(), repr=False)

    def is_empty(self) -> bool:
        return self == Filters()


@dataclass(frozen=True)
class Block:
    days: frozenset                      # weekday numbers, 0 = Monday
    start: int                           # minutes after midnight
    end: int                             # minutes after midnight; less than start = past midnight
    pool: str                            # channel key whose items fill the block
    pool_name: str = ""


@dataclass(frozen=True)
class Schedule:
    blocks: tuple = ()
    default: str = ""                    # channel key for time outside every block
    default_name: str = ""


@dataclass(frozen=True)
class Options:
    order: str | None = None
    dates: tuple | None = None           # (start spec, end spec) as written
    hidden: bool = False
    logo: str | None = None              # a web address for the channel's logo
    items: int | None = None             # public domain channels: how many videos at a time


@dataclass(frozen=True)
class Rule:
    source: str                          # "folder", "smart", "schedule" or a public domain source
    target: str = ""                     # folder path for "folder", the search for a public domain one
    filters: Filters = field(default_factory=Filters)
    schedule: Schedule | None = None
    options: Options = field(default_factory=Options)


def norm_rating(text: str) -> str:
    t = (text or "").strip()
    t = re.sub(r"^[A-Za-z]{2,3}\s*:\s*", "", t)          # country prefix, "US:"
    t = re.sub(r"^rated\s+", "", t, flags=re.I)
    return re.sub(r"\s+", "", t).upper()


def _list(value: str) -> tuple:
    return tuple(v.strip() for v in value.split(",") if v.strip())


def _key(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def _years(word: str, value: str):
    v = value.strip().lower()
    if word == "decade":
        m = re.fullmatch(r"(\d{2}|\d{4})'?s", v)
        if not m:
            raise RuleError(f"decade '{value}': write it like 1980s or 80s")
        y = int(m.group(1))
        if y < 100:
            y += 1900 if y >= 20 else 2000
        if y % 10:
            raise RuleError(f"decade '{value}' does not start a decade")
        return (y, y + 9)
    m = re.fullmatch(r"(\d{4})\s*(?:-|to|\.\.)\s*(\d{4})", v) or re.fullmatch(r"(\d{4})", v)
    if not m:
        raise RuleError(f"years '{value}': write 1984 or 1980-1989")
    a = int(m.group(1))
    b = int(m.group(2)) if m.lastindex and m.lastindex > 1 else a
    return (min(a, b), max(a, b))


WEB_RULES = ("decade", "years", "year", "match")


def parse_options_and_filters(parts, allow_filters: bool, web: bool = False):
    """parts: the ';'-separated pieces after the target. Returns (Filters, Options). With web
    True, the parts belong to a public domain source, which knows years and words only."""
    f: dict = {}
    order, dates, hidden, given, logo, items = None, None, False, 0, None, None
    for raw in parts:
        part = raw.strip()
        if not part:
            continue
        low = part.lower()
        if low in ("hidden", "pool"):
            hidden = True
            continue
        if low == "family":
            if web:
                raise RuleError("'family' can't be used here: public domain videos carry no ratings")
            if not allow_filters:
                raise RuleError("'family' needs a smart: channel")
            f["ratings"] = FAMILY_RATINGS
            given += 1
            continue
        neg = False
        if low.startswith("not "):
            neg, part, low = True, part[4:].strip(), low[4:].strip()
        word, _, value = part.partition(" ")
        word, value = word.lower(), value.strip()
        if word == "order":
            if value.lower() not in ORDERS:
                raise RuleError(f"order '{value}': use one of {', '.join(ORDERS)}")
            order = value.lower()
            continue
        if word == "dates":
            dates = parse_dates(value)
            continue
        if word == "logo":
            logo = _logo(value)
            continue
        if web and word == "items":
            if not value.isdigit() or not 1 <= int(value) <= MAX_ITEMS:
                raise RuleError(f"items '{value}': use a number from 1 to {MAX_ITEMS}")
            items = int(value)
            continue
        if web and (word not in WEB_RULES or (neg and word != "match")):
            raise RuleError(f"'{part}' doesn't work on a public domain channel; it takes years, decade, "
                            "match, not match, items, order, dates, logo and hidden")
        if not web and not allow_filters:
            raise RuleError(f"'{part}' only works on a smart: channel; folders take order, dates and hidden")
        if not value and word not in ("family",):
            raise RuleError(f"'{part}' needs a value")
        given += 1
        if word == "kind":
            if value.lower() not in KINDS:
                raise RuleError(f"kind '{value}': use movies, shows or all")
            f["media"] = KINDS[value.lower()]
        elif word in ("decade", "years", "year"):
            f["years"] = _years(word, value)
        elif word in ("genre", "genres"):
            f["not_genres" if neg else "genres"] = _list(value)
        elif word in ("rating", "ratings"):
            f["ratings"] = tuple(norm_rating(r) for r in _list(value))
        elif word in ("collection", "set", "franchise"):
            f["collections"] = _list(value)
        elif word in ("actor", "actors", "starring"):
            f["actors"] = _list(value)
        elif word in ("director", "directors"):
            f["directors"] = _list(value)
        elif word in ("tag", "tags"):
            f["tags"] = _list(value)
        elif word == "match":
            f["not_words" if neg else "words"] = _list(value)
        elif word == "in":
            f["folders"] = tuple(v.rstrip("/") for v in _list(value))
        else:
            raise RuleError(f"'{part}': unknown rule '{word}'")
    if web and order == "listed":
        raise RuleError("'order listed' needs a smart: channel with an 'in' list")
    if order == "listed" and not f.get("folders"):
        raise RuleError("'order listed' plays the files and folders of an 'in' list in the order "
                        "you write them; add 'in' with that list")
    if allow_filters and not given:
        raise RuleError("add at least one filter, such as 'kind all' for the whole library")
    return Filters(**f), Options(order=order, dates=dates, hidden=hidden, logo=logo, items=items)


def _logo(value: str) -> str:
    v = value.strip()
    if not re.match(r"^https?://[^\s;]+$", v):
        raise RuleError(f"logo '{value}': give the picture's web address, starting https://")
    return v


def _clock(text: str) -> int:
    m = re.fullmatch(r"(\d{1,2})(?::(\d{2}))?\s*(am|pm)?", text.strip().lower())
    if not m:
        raise RuleError(f"time '{text}': write it like 07:00 or 7pm")
    h, mi, ap = int(m.group(1)), int(m.group(2) or 0), m.group(3)
    if ap:
        if not 1 <= h <= 12:
            raise RuleError(f"time '{text}' is not a clock time")
        h = (h % 12) + (12 if ap == "pm" else 0)
    if h > 24 or mi > 59 or (h == 24 and mi):
        raise RuleError(f"time '{text}' is not a clock time")
    return h * 60 + mi


def _days(text: str) -> frozenset:
    t = text.strip().lower()
    if t in DAY_GROUPS:
        return frozenset(DAY_GROUPS[t])
    out = set()
    for piece in t.split(","):
        piece = piece.strip()
        if "-" in piece:
            a, b = (x.strip()[:3] for x in piece.split("-", 1))
            if a not in DAYS or b not in DAYS:
                raise RuleError(f"days '{text}': use names like Mon-Fri, Sat,Sun, daily or weekends")
            d = DAYS[a]
            while True:
                out.add(d)
                if d == DAYS[b]:
                    break
                d = (d + 1) % 7
        else:
            if piece[:3] not in DAYS:
                raise RuleError(f"days '{text}': use names like Mon-Fri, Sat,Sun, daily or weekends")
            out.add(DAYS[piece[:3]])
    return frozenset(out)


BLOCK_RE = re.compile(r"^(?P<days>[A-Za-z,\- ]+?)\s+(?P<start>\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s*-\s*"
                      r"(?P<end>\d{1,2}(?::\d{2})?\s*(?:am|pm)?)\s+(?P<pool>.+)$", re.I)


def parse_schedule(text: str) -> Schedule:
    blocks, default, default_name = [], "", ""
    for raw in text.split(";"):
        part = raw.strip()
        if not part:
            continue
        if part.lower().startswith("else "):
            default_name = part[5:].strip()
            default = _key(default_name)
            continue
        m = BLOCK_RE.match(part)
        if not m:
            raise RuleError(f"'{part}': write a block like 'Sat 07:00-12:00 Cartoons' or 'else Sitcoms'")
        start, end = _clock(m.group("start")), _clock(m.group("end"))
        if start == end:
            raise RuleError(f"'{part}' starts and ends at the same time")
        name = m.group("pool").strip()
        blocks.append(Block(_days(m.group("days")), start, end % 1440 if end != 1440 else 1440, _key(name), name))
    if not blocks and not default:
        raise RuleError("a schedule needs at least one block")
    if not default:
        default, default_name = blocks[0].pool, blocks[0].pool_name
    return Schedule(tuple(blocks), default, default_name)


def parse_target(target: str) -> Rule:
    """The part of a channel line after 'Name ='. Raises RuleError with a plain message."""
    text = target.strip()
    low = text.lower()
    if low.startswith("schedule:"):
        body = text[len("schedule:"):]
        parts = body.split(";")
        if any(p.strip().lower() == "hidden" for p in parts):
            raise RuleError("a schedule channel cannot be hidden")
        logos = [p for p in parts if p.strip().lower().startswith("logo ")]
        logo = _logo(logos[-1].strip()[5:]) if logos else None
        rest = ";".join(p for p in parts if p not in logos)
        return Rule("schedule", schedule=parse_schedule(rest), options=Options(logo=logo))
    if low.startswith("smart:"):
        parts = text[len("smart:"):].split(";")
        filters, options = parse_options_and_filters(parts, allow_filters=True)
        return Rule("smart", filters=filters, options=options)
    if low.startswith("folder:"):
        text = text[len("folder:"):].strip()
    m = re.match(r"^([a-z]+):(?!//)", low)
    if m and m.group(1) in WEB_SOURCES:
        from .sources.public import check_target          # here, because sources use this module
        source = WEB_SOURCES[m.group(1)]
        parts = text[m.end():].split(";")
        search = re.sub(r"\s+", " ", parts[0]).strip()
        problem = check_target(source, search)
        if problem:
            raise RuleError(problem)
        filters, options = parse_options_and_filters(parts[1:], allow_filters=False, web=True)
        return Rule(source, target=search, filters=filters, options=options)
    parts = text.split(";")
    folder = parts[0].strip()
    if re.match(r"^[a-z][a-z0-9_]*:", folder, re.I) and not folder.startswith("/"):
        raise RuleError(f"unknown source '{folder.split(':', 1)[0]}'; use a folder, smart:, "
                        "schedule:, archive:, nasa:, openimages: or loc:")
    if not folder.startswith("/"):
        raise RuleError("the folder must be a full path inside the container, such as /library/TV/Show")
    _, options = parse_options_and_filters(parts[1:], allow_filters=False)
    return Rule("folder", target=folder.rstrip("/") or "/", options=options)


# -- matching -------------------------------------------------------------------------------

def _fold(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").casefold()).strip()


def _any_equal(wanted, have) -> bool:
    have = {_fold(h) for h in have}
    return any(_fold(w) in have for w in wanted)


WORD = r"[^\W_]+(?:'[^\W_]+)*"             # letters of any language, and digits


def has_word(text: str, wanted) -> bool:
    """True when any of the wanted words or phrases is in text, as whole words."""
    joined = " " + " ".join(re.findall(WORD, _fold(text))) + " "
    return any(f" {' '.join(re.findall(WORD, _fold(w)))} " in joined for w in wanted)


def matches(entry, f: Filters) -> bool:
    if f.media and entry.media != f.media:
        return False
    if f.years and not (entry.year and f.years[0] <= entry.year <= f.years[1]):
        return False
    if f.genres and not _any_equal(f.genres, entry.genres):
        return False
    if f.not_genres and _any_equal(f.not_genres, entry.genres):
        return False
    if f.ratings and norm_rating(entry.rating) not in f.ratings:
        return False                                  # no rating = not shown on a rated channel
    if f.collections and not any(_fold(c) in _fold(entry.collection) for c in f.collections
                                 if entry.collection):
        return False
    if f.actors and not _any_equal(f.actors, entry.actors):
        return False
    if f.directors and not _any_equal(f.directors, entry.directors):
        return False
    if f.tags and not _any_equal(f.tags, entry.tags):
        return False
    if f.not_words and has_word(" ".join([entry.title, entry.sub_title, entry.collection, *entry.tags,
                                          *entry.genres]), f.not_words):
        return False
    if f.words:
        hay = " ".join([entry.title, entry.sub_title, entry.collection, *entry.tags, *entry.genres])
        words = re.findall(r"[a-z0-9']+", _fold(hay))
        joined = " " + " ".join(words) + " "
        if not any(f" {_fold(w)} " in joined for w in f.words):
            return False
    if f.folders and not any(entry.source_file == d or entry.source_file.startswith(d + "/")
                             for d in f.folders):
        return False
    return True


# -- dates ----------------------------------------------------------------------------------

def _nth_weekday(year, month, weekday, n):
    d = date(year, month, 1)
    d += timedelta(days=(weekday - d.weekday()) % 7)
    return d + timedelta(weeks=n - 1)


def _last_weekday(year, month, weekday):
    nxt = date(year + (month == 12), month % 12 + 1, 1)
    d = nxt - timedelta(days=1)
    return d - timedelta(days=(d.weekday() - weekday) % 7)


def _easter(year):
    """Gregorian Easter Sunday (anonymous Gregorian algorithm)."""
    a, b, c = year % 19, year // 100, year % 100
    d, e = b // 4, b % 4
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = c // 4, c % 4
    l_ = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l_) // 451
    month = (h + l_ - 7 * m + 114) // 31
    day = ((h + l_ - 7 * m + 114) % 31) + 1
    return date(year, month, day)


HOLIDAYS = {
    "newyear": lambda y: date(y, 1, 1),
    "valentines": lambda y: date(y, 2, 14),
    "stpatricks": lambda y: date(y, 3, 17),
    "easter": _easter,
    "mothersday": lambda y: _nth_weekday(y, 5, 6, 2),
    "memorialday": lambda y: _last_weekday(y, 5, 0),
    "fathersday": lambda y: _nth_weekday(y, 6, 6, 3),
    "july4": lambda y: date(y, 7, 4),
    "laborday": lambda y: _nth_weekday(y, 9, 0, 1),
    "halloween": lambda y: date(y, 10, 31),
    "thanksgiving": lambda y: _nth_weekday(y, 11, 3, 4),    # US: fourth Thursday of November
    "christmaseve": lambda y: date(y, 12, 24),
    "christmas": lambda y: date(y, 12, 25),
    "newyearseve": lambda y: date(y, 12, 31),
}


def _day_spec(text: str):
    t = text.strip().lower().replace(" ", "").replace("'", "")
    m = re.fullmatch(r"(\d{1,2})-(\d{1,2})", t)
    if m:
        mo, d = int(m.group(1)), int(m.group(2))
        date(2024, mo, d)                                     # raises for a bad date
        return ("md", mo, d, 0)
    m = re.fullmatch(r"([a-z0-9]+?)([+-]\d{1,3})?", t)
    if m and m.group(1) in HOLIDAYS:
        return ("h", m.group(1), 0, int(m.group(2) or 0))
    raise RuleError(f"date '{text}': use MM-DD (12-01) or a holiday such as thanksgiving, "
                    f"christmas or halloween-14")


def parse_dates(value: str) -> tuple:
    a, sep, b = value.partition("..")
    if not sep:
        raise RuleError(f"dates '{value}': write start..end, such as thanksgiving..01-01")
    try:
        return (_day_spec(a), _day_spec(b))
    except ValueError as exc:
        raise RuleError(str(exc) if isinstance(exc, RuleError) else f"dates '{value}': not a real date") from exc


def _resolve(spec, year) -> date:
    if spec[0] == "md":
        return date(year, spec[1], spec[2])
    return HOLIDAYS[spec[1]](year) + timedelta(days=spec[3])


def window_for(dates, year):
    """(first day, last day) of the window that starts in year; the last day may be next year."""
    start = _resolve(dates[0], year)
    end = _resolve(dates[1], year)
    if end < start:
        end = _resolve(dates[1], year + 1)
    return start, end


def on_air(dates, today: date) -> bool:
    if not dates:
        return True
    for y in (today.year - 1, today.year):
        s, e = window_for(dates, y)
        if s <= today <= e:
            return True
    return False


def next_start(dates, today: date):
    """The first day the channel comes back, or None if it is on now."""
    if on_air(dates, today):
        return None
    for y in (today.year, today.year + 1):
        s, _ = window_for(dates, y)
        if s > today:
            return s
    return None
