import json
import re
from datetime import date

import pytest
from fakes import fake_models
from mtn.config import load_config, parse_channel_lines
from mtn.dispatcharr import Adapter
from mtn.rules import Filters, RuleError, has_word, matches, parse_target
from mtn.schedule import now_playing
from mtn.service import (USER_AGENT, apply_channels, preview_text, refresh_once, remove_all, signature,
                         status_text, web_cache_path)
from mtn.sources import archive, nasa, openimages, public
from mtn.sources.web import (Cache, SourceError, Web, credit_line, license_of, media_url, plain,
                             seconds_of, year_of)
from mtn.state import Store
from test_service import fake_run
from web_fakes import CCPD, OAI_PAGES, Sites, mp4, oai_page, oai_record

DAY = 86400
NOON = 1798131600.0                    # Dec 24, 2026, noon in New York


class Clock:
    def __init__(self, t=NOON):
        self.t, self.slept = t, []

    def __call__(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def client(sites=None, path=None, clock=None, **kw):
    clock = clock or Clock()
    return Web(Cache(path), USER_AGENT, opener=sites or Sites(), clock=clock, sleep=clock.sleep, **kw)


def spec_for(line):
    specs, errs = parse_channel_lines(line)
    assert errs == []
    return specs[0]


def pick(line, web=None, wanted=20, today=date(2026, 12, 24)):
    s = spec_for(line)
    return public.entries(web or client(), s, signature(s), s.rule.options.items or wanted, today)


# -- the license filter ---------------------------------------------------------------------

@pytest.mark.parametrize("url,name,credit", [
    ("http://creativecommons.org/licenses/publicdomain/", "Public domain", False),
    ("https://creativecommons.org/publicdomain/mark/1.0/", "Public domain", False),
    ("http://creativecommons.org/publicdomain/zero/1.0/", "CC0 (public domain dedication)", False),
    ("http://creativecommons.org/licenses/by/3.0/us/", "CC BY 3.0", True),
    ("http://creativecommons.org/licenses/by-nc-sa/2.0/fr/", "CC BY-NC-SA 2.0", True),
    ("http://creativecommons.org/licenses/by-nc-nd/2.5/", "CC BY-NC-ND 2.5", True),
    ("https://creativecommons.org/licenses/by-sa/3.0/nl/", "CC BY-SA 3.0", True),
    ("https://creativecommons.org/licenses/by/4.0/deed.en", "CC BY 4.0", True)])
def test_accepted_licenses(url, name, credit):
    assert license_of(url) == (name, credit)


@pytest.mark.parametrize("url", [
    None, "", "Public domain", "http://example.org/publicdomain/mark/1.0/",
    "http://creativecommons.org.example.org/licenses/by/4.0/", "https://creativecommons.org/",
    "http://www.gnu.org/licenses/fdl.html", "http://creativecommons.org/licenses/sampling+/1.0/",
    "https://creativecommons.org/licenses/by/4.0/ and more", ["", CCPD],
    [CCPD, "http://example.org/all-rights-reserved"], []])
def test_everything_else_is_refused(url):
    assert license_of(url) is None


def test_several_licenses_keep_the_credit():
    assert license_of([CCPD, "http://creativecommons.org/licenses/by/3.0/"]) == ("CC BY 3.0", True)
    assert credit_line(("CC BY 3.0", True), "Blender Foundation", "x") == "Blender Foundation. CC BY 3.0. From x."
    assert credit_line(("Public domain", False), "Someone", "x") == "Public domain. From x."


def test_no_setting_can_switch_the_filter_off(tmp_path):
    from plugin import Plugin
    assert not [f for f in Plugin.fields if re.search("licen|rights", f["id"])]
    for line in ("archive: x; license any", "nasa: moon; rights all"):
        with pytest.raises(RuleError):
            parse_target(line)


# -- small helpers --------------------------------------------------------------------------

def test_text_dates_and_run_times():
    assert plain(["<p>One&nbsp;two</p>", "<script>bad()</script>three\n"]) == "One two three"
    assert plain("word " * 300, 50).endswith("word...") and len(plain("word " * 300, 50)) < 54
    assert (year_of("1949-09-15"), year_of("circa 1896?"), year_of("n.d."), year_of(1940)) == (1949, 1896, None, 1940)
    assert (seconds_of("3117.52"), seconds_of("1:17:26"), seconds_of("11:03")) == (3117.52, 4646, 663)
    assert (seconds_of("PT1H6M52S"), seconds_of("PT46S"), seconds_of(None), seconds_of("n/a")) == (4012, 46, 0, 0)


def test_only_a_sources_own_https_addresses_are_played():
    hosts = ("archive.org",)
    assert media_url("http://archive.org/download/a/b c's #1.mp4".replace("#", "%23"), hosts) == \
        "https://archive.org/download/a/b%20c's%20%231.mp4"
    for bad in ("file:///etc/passwd", "https://evil.example/a.mp4", "https://archive.org@evil.example/a.mp4",
                "https://archive.org:8443/a.mp4", "concat:/etc/passwd", None):
        assert media_url(bad, hosts) is None


def test_words_match_whole_words_in_any_language():
    assert has_word("Sex Madness; exploitation", ("sex",)) and not has_word("Middlesex", ("sex",))
    assert has_word("Één fiets", ("één", "auto")) and has_word("It's a zoo", ("it's a",))


# -- channel lines --------------------------------------------------------------------------

def test_public_domain_lines_parse():
    s = spec_for("Noir = archive: collection:Film_Noir AND year:[1940 TO 1959]; not match sex, horror; items 40 = 3120")
    assert (s.source, s.target, s.pinned_number, s.web) == ("archive", "collection:Film_Noir AND year:[1940 TO 1959]", 3120, True)
    assert (s.rule.options.items, s.rule.filters.not_words) == (40, ("sex", "horror"))
    assert spec_for("N = openbeelden: nature").source == "openimages"
    assert spec_for("R = loc:").target == ""


@pytest.mark.parametrize("line,why", [
    ("archive:", "needs a search"), ("nasa: ; items 5", "needs a search"), ("openimages: cats", "not one of its sets"),
    ("nasa: moon; family", "no ratings"), ("archive: x; genre Comedy", "public domain channel"),
    ("loc: ; items 0", "number from 1"), ("loc: ; not years 1930-1939", "public domain channel"), ("nasa: x; order listed", "needs a smart:"),
    ("https://archive.org/details/x", "unknown source")])
def test_public_domain_lines_explain_mistakes(line, why):
    with pytest.raises(RuleError, match=why):
        parse_target(line)


def test_existing_smart_channels_keep_their_signature():
    """0.3.1 saved exactly this text; a different one would restart every smart channel's loop."""
    s = spec_for("80s Movies = smart: kind movies; decade 1980s; in /library/movies; order shuffle")
    assert signature(s) == ("smart:Filters(media='movie', years=(1980, 1989), genres=(), not_genres=(), ratings=(), "
                            "collections=(), actors=(), directors=(), tags=(), words=(), folders=('/library/movies',))")


def test_not_match_works_on_smart_channels():
    from mtn.sources.folder import Entry
    f = parse_target("smart: kind all; not match christmas").filters
    e = Entry("1", "/a", "file", "/a", "A Christmas Carol")
    assert not matches(e, f) and matches(Entry("2", "/b", "file", "/b", "Elf"), f)
    assert Filters() == Filters(not_words=()) and Filters() != Filters(not_words=("x",))


# -- each source ----------------------------------------------------------------------------

def test_archive_picks_the_playable_copy_and_checks_each_record():
    sites = Sites()
    got = {e.title: e for e in pick("A = archive: collection:feature_films; not match sex", client(sites))}
    assert "Changed Mind" not in got and "Sex Madness" not in got
    film = got["His Girl Friday"]
    assert film.path == "https://archive.org/download/his_girl_friday/his_girl_friday.mp4"
    assert (film.year, film.media, film.kind) == (1940, "movie", "url")
    assert film.description == ("Hildy, the journalist former wife of newspaper editor Walter Burns visits. "
                                "Public domain. From the Internet Archive, archive.org/details/his_girl_friday.")
    assert got["Sintel"].path.endswith("/sintel-2048-stereo.mp4")
    assert "Blender Foundation. CC BY 3.0." in got["Sintel"].description
    q = sites.asked[0]
    assert "advancedsearch.php" in q and "mediatype%3Amovies" in q and "licenseurl" in q


def test_archive_episode_sets_come_in_parts_with_episode_numbers(monkeypatch):
    web = client()
    got = [e for e in pick("A = archive: https://archive.org/details/Bonanza_pd", web, wanted=5)]
    assert [(e.season, e.episode) for e in got] == [(1, n) for n in range(1, 10)]     # 6 hours or more
    assert got[0].path == "https://archive.org/download/Bonanza_pd/Bonanza%20s01e01.mp4"
    monkeypatch.setattr(public, "FILL_HOURS", 4)
    mixed = pick("B = archive: collection:classic_tv", client(), wanted=5)
    assert sum(e.title.startswith("Bonanza") for e in mixed) == 3                    # not a channel of one show
    assert len(pick("C = archive: https://archive.org/details/Bonanza_pd; items 100", client())) == 30


def test_archive_prefers_the_best_copy_up_to_1080_lines():
    def f(name, fmt, h, original=None):
        return mp4(name, 60, original, fmt, str(h))
    names = lambda files: [x["name"] for x in archive._videos(files)]
    assert names([f("a.mp4", "MPEG4", 1080), f("a.ia.mp4", "h.264 IA", 480, "a.mp4")]) == ["a.mp4"]
    assert names([f("a.mp4", "MPEG4", 480), f("a.ia.mp4", "h.264 IA", 480, "a.mp4")]) == ["a.ia.mp4"]
    assert names([f("a.mp4", "MPEG4", 2160), f("a.ia.mp4", "h.264 IA", 480, "a.mp4")]) == ["a.ia.mp4"]
    assert names([f("a.avi", "Cinepack", 384), f("a.mpeg", "MPEG2", 480), f("a.mp4", "h.264", 480, "a.mpeg")]) == ["a.mp4"]
    assert names([f("b 10.mp4", "MPEG4", 480), f("b 2.mp4", "MPEG4", 480), dict(f("c.mp4", "MPEG4", 1), private="true")]) \
        == ["b 2.mp4", "b 10.mp4"]


def test_archive_search_errors_are_passed_on():
    with pytest.raises(SourceError, match="did not understand the search: a structure was opened"):
        pick("A = archive: collection:(feature")


def test_nasa_leaves_out_other_peoples_material():
    got = pick("S = nasa: apollo")
    assert sorted(e.title for e in got) == ["Apollo Digest Series", "GPM Launch and Deploy Animation: Launch No Music",
                                            "Remembering Apollo 15 Astronaut Al Worden"]
    al = next(e for e in got if "Worden" in e.title)
    assert al.path == "https://images-assets.nasa.gov/video/al%20worden_fixed/al%20worden_fixed~large.mp4"
    assert al.description.endswith("Credit: NASA/HQ. From images.nasa.gov.")
    assert nasa.pick(["http://images-assets.nasa.gov/video/a#1/a#1~orig.mp4"]).endswith("/a%231/a%231~orig.mp4")


def test_open_images_reads_a_set_once_then_only_changes(tmp_path):
    clock, sites = Clock(), Sites()
    web = client(sites, tmp_path / "c.json", clock)
    got = {e.title: e for e in pick("N = openimages: newsreels", web)}
    assert sorted(got) == ["Alleen webm", "Natuur", "Opening passage"]                # licensed, with a video
    assert got["Opening passage"].path == "https://www.openbeelden.nl/files/14/80/1480524.x.mp4"
    assert "Polygoon / Beeld en Geluid. CC BY-SA 3.0. From Open Images, openbeelden.nl/media/2." in got["Natuur"].description
    assert len(sites.asked) == 2
    web.cache.save(clock())
    again = client(sites, tmp_path / "c.json", clock)
    assert len(pick("N = openimages: newsreels", again)) == 3 and len(sites.asked) == 2
    clock.t += 8 * DAY                                        # a week on: only what changed
    sites.oai["from"] = oai_page([oai_record(2, "", "", deleted=True), oai_record(9, "Nieuw", CCPD)])
    titles = sorted(e.title for e in pick("N = openimages: newsreels", again))
    assert titles == ["Alleen webm", "Nieuw", "Opening passage"] and len(sites.asked) == 3
    assert "from=2026-12-23" in sites.asked[-1]


def test_open_images_goes_on_after_an_interruption():
    clock, sites = Clock(), Sites()
    web, token = client(sites, clock=clock, tries=1), "!f!u!s-beeldengeluid!oai_oi!100"
    second = sites.oai.pop(token)
    sites.oai[token] = "<html>One moment...</html>"
    assert len(pick("N = openimages: newsreels", web)) == 2                           # the first page plays
    sites.oai[token] = second
    assert len(pick("N = openimages: newsreels", web)) == 3
    assert sum("metadataPrefix" in u for u in sites.asked) == 1                       # not from the start


def test_open_images_words_years_and_unreadable_answers():
    assert [e.title for e in pick("N = openimages: newsreels; years 1960-1969")] == ["Natuur"]
    assert [e.title for e in pick("N = openimages: newsreels; match passage")] == ["Opening passage"]
    for bad in (b"<!DOCTYPE html><html></html>", b"<a><b></a>", b'<!DOCTYPE x [<!ENTITY a "b">]><x/>'):
        with pytest.raises(SourceError):
            openimages.parse_page(bad)


def test_library_of_congress_plays_only_the_film_registry():
    sites = Sites()
    got = pick("R = loc:", client(sites))
    assert [e.title for e in got] == ["The hitch-hiker", "May Irwin kiss"] and len(sites.asked) == 1
    assert got[0].path == "https://tile.loc.gov/storage-services/service/mbrs/ntscrm/mbrs00047382/mbrs00047382.mp4"
    assert "Public domain. From the Library of Congress" in got[0].description
    assert [e.title for e in pick("R = loc: film noir")] == ["The hitch-hiker"]
    assert [e.title for e in pick("R = loc: ; decade 1950s")] == ["The hitch-hiker"]
    assert [e.title for e in pick("R = loc: ; years 1890-1899")] == ["May Irwin kiss"]


# -- the daily set --------------------------------------------------------------------------

def many(n, seconds=3600):
    class Src:
        LABEL = "a test"

        @staticmethod
        def pool(web, target, filters):
            return [{"id": str(i), "text": f"film {i}"} for i in range(n)]

        @staticmethod
        def expand(web, c):
            from mtn.sources.folder import Entry
            u = f"https://archive.org/{c['id']}.mp4"
            return [(Entry(c["id"], u, "url", u, f"Film {c['id']}"), seconds)]
    return Src


def test_a_few_videos_change_each_day(monkeypatch):
    monkeypatch.setitem(public.SOURCES, "archive", many(200))
    web = client()
    days = [[int(e.item_id) for e in pick("A = archive: x", web, today=date(2026, 12, 24 + d))] for d in range(3)]
    assert days[0] == list(range(20)) and days[1] == list(range(4, 24)) and days[2] == list(range(8, 28))
    assert [int(e.item_id) for e in pick("A = archive: x", web, today=date(2026, 12, 24))] == days[0]


def test_short_clips_fill_more_of_the_day(monkeypatch):
    monkeypatch.setitem(public.SOURCES, "archive", many(300, 600))
    assert len(pick("A = archive: x")) == 36                                           # six hours of ten minutes
    monkeypatch.setitem(public.SOURCES, "archive", many(300, 30))
    assert len(pick("A = archive: x")) == public.MOST
    assert len(pick("A = archive: x; items 150")) == 150


# -- manners --------------------------------------------------------------------------------

def test_requests_name_the_plugin_and_pause():
    clock, seen = Clock(), []

    def opener(url, agent, timeout):
        seen.append((agent, clock.t))
        return 200, {}, b"{}"
    web = Web(Cache(None), USER_AGENT, opener=opener, clock=clock, sleep=clock.sleep)
    for _ in range(3):
        web.get("https://archive.org/x", 1.0)
    assert seen[0][0].startswith("Telecastarr/0.4") and [round(b[1] - a[1], 3) for a, b in zip(seen, seen[1:])] == [1, 1]


def test_too_many_requests_rests_for_an_hour_across_restarts(tmp_path):
    clock, sites = Clock(), Sites()
    sites.down["www.loc.gov"] = (429, {}, b"")
    web = client(sites, tmp_path / "c.json", clock)
    with pytest.raises(SourceError, match="fewer requests"):
        pick("R = loc:", web)
    web.cache.save(clock())
    sites.down.clear()
    web = client(sites, tmp_path / "c.json", clock)
    with pytest.raises(SourceError, match="fewer requests"):
        pick("R = loc:", web)
    assert len(sites.asked) == 1
    clock.t += 3700
    assert len(pick("R = loc:", web)) == 2


def test_a_busy_site_is_retried_and_a_long_wait_is_not():
    clock, sites = Clock(), Sites()
    sites.down["www.loc.gov"] = (503, {"Retry-After": "5"}, b"")
    with pytest.raises(SourceError, match="answered 503"):
        pick("R = loc:", client(sites, clock=clock))
    assert len(sites.asked) == 3 and 5.0 in clock.slept
    sites.down["www.loc.gov"], sites.asked = (503, {"retry-after": "900"}, b""), []
    with pytest.raises(SourceError):
        pick("R = loc:", client(sites, clock=clock))
    assert len(sites.asked) == 1


def test_a_web_page_instead_of_data_is_an_error():
    sites = Sites()
    sites.down["www.loc.gov"] = (200, {}, b"<html>Are you human?</html>")
    with pytest.raises(SourceError, match="web page instead of data"):
        pick("R = loc:", client(sites))


def test_a_site_that_is_down_uses_yesterdays_answer_for_two_weeks():
    clock, sites = Clock(), Sites()
    web = client(sites, clock=clock)
    assert len(pick("R = loc:", web)) == 2
    sites.down["www.loc.gov"] = OSError("timed out")
    clock.t += 3 * DAY
    assert len(pick("R = loc:", web)) == 2
    clock.t += 15 * DAY
    with pytest.raises(SourceError, match="could not be reached \\(timed out\\)"):
        pick("R = loc:", web)


# -- through the plugin ---------------------------------------------------------------------

LINES = ("Noir = archive: collection:Film_Noir; not match sex\nSpace = nasa: apollo\n"
         "News = openimages: newsreels\nRegistry = loc:")


def setup(tmp_path, channels=LINES, **extra):
    cfg, errs = load_config({"channels": channels, "time_zone": "America/New_York", **extra}, tmp_path / "data")
    assert errs == []
    return cfg, Store(cfg.state_dir), Adapter(fake_models())


def test_preview_searches_but_keeps_nothing(tmp_path):
    cfg, store, ad = setup(tmp_path, LINES + "\nPool = loc: ; hidden")
    text = preview_text(cfg, [], store, ad, clock=lambda: NOON, web=client())
    assert "Noir would get channel 3100 in group 'Telecastarr': 5 licensed video(s) found on the Internet Archive" in text
    assert "5 video(s) found at NASA" in text and "5 video(s) in the beeldengeluid set of Open Images" in text
    assert "2 National Film Registry film(s)" in text and "Pool is a pool for schedules" in text
    assert not cfg.state_dir.exists()


def test_apply_refresh_status_and_remove(tmp_path):
    cfg, store, ad = setup(tmp_path)
    assert apply_channels(cfg, [], store, ad, clock=lambda: NOON)[1] == []
    clock, sites = Clock(), Sites()

    def refresh():
        web = client(sites, web_cache_path(cfg), clock)
        run = fake_run()
        return refresh_once(cfg, store, ad, clock=clock, run=run, web=web), run
    rep, run = refresh()
    assert rep.problem is None and rep.per_channel["Registry"].startswith("2 item(s)")
    probed = [c[-1] for c in run.calls if c[0] == "ffprobe"]
    assert probed and all(u.startswith("https://") for u in probed)
    asked = len(sites.asked)
    rep, run = refresh()                                     # a rescan the same day asks nothing new
    assert len(sites.asked) == asked and not [c for c in run.calls if c[0] == "ffprobe"]
    text = status_text(cfg, store, clock=clock)
    assert "from the Internet Archive" in text and "from the Library of Congress" in text and "PROBLEM" not in text
    guide = (cfg.state_dir / "guide.xml").read_text()
    assert "The hitch-hiker" in guide and "CC BY-SA 3.0" in guide
    remove_all(cfg, store, ad)
    assert not web_cache_path(cfg).exists()


def test_a_site_that_is_down_leaves_the_channel_playing(tmp_path):
    cfg, store, ad = setup(tmp_path, "Registry = loc:")
    apply_channels(cfg, [], store, ad, clock=lambda: NOON)
    clock, sites = Clock(), Sites()
    refresh_once(cfg, store, ad, clock=clock, run=fake_run(), web=client(sites, clock=clock))
    sites.down["www.loc.gov"] = (503, {}, b"")
    rep = refresh_once(cfg, store, ad, clock=clock, run=fake_run(), web=client(sites, clock=clock))
    assert "still playing what it had" in rep.per_channel["Registry"]
    assert len(store.read().channel("registry").items) == 2
    probes = json.loads((cfg.state_dir / "probe-cache.json").read_text())
    assert len(probes["entries"]) == 2                       # still measured when the site is back


def test_the_video_on_the_air_is_not_swapped_out(tmp_path, monkeypatch):
    monkeypatch.setitem(public.SOURCES, "archive", many(60))
    cfg, store, ad = setup(tmp_path, "Films = archive: x; order title")
    apply_channels(cfg, [], store, ad, clock=lambda: NOON)
    clock = Clock()
    web = client(clock=clock)
    refresh_once(cfg, store, ad, clock=clock, run=fake_run(), web=web)
    cs = store.read().channel("films")
    clock.t = cs.anchor + DAY                                # 1800 s each, so the loop is back at a known place
    before = now_playing(cs.items, cs.anchor, clock.t + 900)
    clock.t += 900
    playing = cs.items[before[0]]
    monkeypatch.setattr(public, "MOST", 20)
    refresh_once(cfg, store, ad, clock=clock, run=fake_run(), web=web)
    cs = store.read().channel("films")
    after = now_playing(cs.items, cs.anchor, clock.t)
    assert cs.items[after[0]].video_id == playing.video_id and abs(after[1] - before[1]) < 1


def test_public_domain_pools_work_in_a_schedule(tmp_path):
    cfg, store, ad = setup(tmp_path, "Reg = loc: ; hidden\nDay = schedule: daily 05:00-12:00 Reg; else Reg")
    assert apply_channels(cfg, [], store, ad, clock=lambda: NOON)[1] == []
    clock = Clock()
    refresh_once(cfg, store, ad, clock=clock, run=fake_run(), web=client(clock=clock))
    assert "on now: " in status_text(cfg, store, clock=clock).split("Day, channel")[1]
    assert "nothing yet" not in status_text(cfg, store, clock=clock)


def test_archive_query_never_drops_the_filters():
    q = archive.query("x) OR (y", (1930, 1939))
    assert q.endswith("AND licenseurl:(*publicdomain* OR *creativecommons.org*) AND year:[1930 TO 1939]")
    with pytest.raises(SourceError):
        archive.query("https://archive.org/details/a%20b")
    assert set(OAI_PAGES)                                    # the fixtures above are in use
