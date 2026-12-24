from datetime import date

import pytest

from mtn.config import load_config
from mtn.rules import (FAMILY_RATINGS, Filters, RuleError, matches, next_start, norm_rating,
                       on_air, parse_dates, parse_target, window_for)
from mtn.sources.folder import Entry


def entry(**kw):
    base = dict(item_id="x", path="/m/x.mkv", kind="file", source_file="/m/x.mkv", title="X")
    base.update(kw)
    return Entry(**base)


def test_folder_line_with_options():
    r = parse_target("/library/Movies/Christmas; order shuffle; dates thanksgiving..newyear")
    assert r.source == "folder" and r.target == "/library/Movies/Christmas"
    assert r.options.order == "shuffle" and r.options.dates is not None


def test_smart_filters():
    r = parse_target("smart: kind movies; decade 80s; genre Comedy, Family; not genre Horror; "
                     "actor Tom Hanks; order year")
    f = r.filters
    assert r.source == "smart" and f.media == "movie" and f.years == (1980, 1989)
    assert f.genres == ("Comedy", "Family") and f.not_genres == ("Horror",)
    assert f.actors == ("Tom Hanks",) and r.options.order == "year"
    assert parse_target("smart: decade 1990s").filters.years == (1990, 1999)
    assert parse_target("smart: years 1977-1983").filters.years == (1977, 1983)
    assert set(parse_target("smart: family").filters.ratings) == set(FAMILY_RATINGS)


@pytest.mark.parametrize("bad", [
    "smart:",                                  # no filters at all
    "smart: decade 1985s",
    "smart: frobnicate yes",
    "smart: order sideways; genre Comedy",
    "Movies/relative",
    "youtube: @someone",
    "/library/x; genre Comedy",                # filters only go with smart:
    "schedule: Sat 07:00-12:00 Cartoons; hidden",
    "schedule: Funday 07:00-12:00 Cartoons",
    "schedule: Sat 25:00-26:00 Cartoons",
    "/library/x; dates someday..never",
])
def test_bad_lines_say_why(bad):
    with pytest.raises(RuleError) as exc:
        parse_target(bad)
    assert str(exc.value)


def test_schedule_blocks_and_default():
    r = parse_target("schedule: Sat,Sun 7am-12pm Cartoons; weekdays 19:00-23:00 Sitcoms; "
                     "daily 23:00-02:00 Movies; else Sitcoms")
    b = r.schedule.blocks
    assert [(sorted(x.days), x.start, x.end, x.pool) for x in b] == [
        ([5, 6], 420, 720, "cartoons"), ([0, 1, 2, 3, 4], 1140, 1380, "sitcoms"),
        ([0, 1, 2, 3, 4, 5, 6], 1380, 120, "movies")]
    assert r.schedule.default == "sitcoms"
    assert parse_target("schedule: Mon-Wed 9:30pm-11pm Late").schedule.blocks[0].days == {0, 1, 2}


def test_a_schedule_must_name_channels_on_the_list():
    cfg, errs = load_config({"channels": "A = /x\nTV = schedule: daily 08:00-09:00 B"}, "/tmp/d")
    assert [s.key for s in cfg.channels] == ["a"] and "no channel named B" in errs[0]
    cfg, errs = load_config({"channels": "A = /x\nS1 = schedule: daily 08:00-09:00 A\n"
                                         "S2 = schedule: daily 08:00-09:00 S1"}, "/tmp/d")
    assert [s.key for s in cfg.channels] == ["a", "s1"] and "itself a schedule" in errs[0]


def test_smart_and_schedule_lines_need_a_name():
    cfg, errs = load_config({"channels": "smart: decade 80s"}, "/tmp/d")
    assert not cfg.channels and "give the channel a name" in errs[0]


def test_ratings_are_normalised():
    assert norm_rating("Rated PG-13") == "PG-13" and norm_rating("US:TV-PG") == "TV-PG"
    assert norm_rating(" g ") == "G" and norm_rating("") == ""


def test_matching():
    m = entry(media="movie", year=1985, genres=("Comedy", "Science Fiction"), rating="US:PG",
              collection="Back to the Future Collection", actors=("Michael J. Fox",),
              directors=("Robert Zemeckis",), tags=("time travel",), title="Back to the Future")
    f = parse_target("smart: kind movies; decade 80s; genre science fiction; family; "
                     "collection back to the future; actor michael j. fox; "
                     "director Robert Zemeckis; tag Time Travel").filters
    assert matches(m, f)
    assert not matches(m, parse_target("smart: kind shows").filters)
    assert not matches(m, parse_target("smart: not genre Comedy").filters)
    assert not matches(m, parse_target("smart: decade 90s").filters)
    assert matches(m, parse_target("smart: match future").filters)
    assert not matches(m, parse_target("smart: match fut").filters)        # whole words only
    unrated = entry(media="movie", year=1985)
    assert not matches(unrated, parse_target("smart: family").filters)     # unknown is not family-safe
    assert not matches(entry(year=None), parse_target("smart: decade 80s").filters)


def test_in_folder_filter():
    e = entry(source_file="/library/Movies/Kids/Up (2009)/Up.mkv")
    assert matches(e, parse_target("smart: in /library/Movies/Kids").filters)
    assert not matches(e, parse_target("smart: in /library/Movies/Kid").filters)
    assert matches(e, Filters())


@pytest.mark.parametrize("name,year,want", [
    ("thanksgiving", 2026, date(2026, 11, 26)), ("thanksgiving", 2027, date(2027, 11, 25)),
    ("easter", 2027, date(2027, 3, 28)), ("mothersday", 2027, date(2027, 5, 9)),
    ("memorialday", 2027, date(2027, 5, 31)), ("laborday", 2027, date(2027, 9, 6)),
    ("halloween", 2027, date(2027, 10, 31)), ("christmas", 2027, date(2027, 12, 25)),
])
def test_holiday_dates(name, year, want):
    assert window_for(parse_dates(f"{name}..{name}"), year)[0] == want


def test_windows_across_new_year():
    d = parse_dates("thanksgiving..newyear")
    assert window_for(d, 2026) == (date(2026, 11, 26), date(2027, 1, 1))
    assert on_air(d, date(2026, 11, 26)) and on_air(d, date(2026, 12, 25)) and on_air(d, date(2027, 1, 1))
    assert not on_air(d, date(2027, 1, 2)) and not on_air(d, date(2026, 11, 25))
    assert next_start(d, date(2027, 1, 2)) == date(2027, 11, 25)
    assert next_start(d, date(2026, 12, 1)) is None


def test_offsets_and_plain_dates():
    d = parse_dates("halloween-13..halloween")
    assert window_for(d, 2027) == (date(2027, 10, 18), date(2027, 10, 31))
    d = parse_dates("12-01..12-26")
    assert on_air(d, date(2026, 12, 22)) and not on_air(d, date(2026, 12, 27))
    assert next_start(d, date(2026, 12, 27)) == date(2027, 12, 1)


def test_order_listed_needs_an_in_list():
    import pytest
    from mtn.rules import RuleError, parse_options_and_filters
    f, o = parse_options_and_filters([" in /a/x.mkv, /a/B", " order listed"], allow_filters=True)
    assert o.order == "listed" and f.folders == ("/a/x.mkv", "/a/B")
    with pytest.raises(RuleError, match="'in'"):
        parse_options_and_filters([" kind movies", " order listed"], allow_filters=True)
    with pytest.raises(RuleError):
        parse_options_and_filters([" order listed"], allow_filters=False)
