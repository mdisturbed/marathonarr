"""Smart, hidden, holiday and schedule channels, end to end through Apply and Refresh."""
from datetime import datetime, timezone
from pathlib import Path

from fakes import fake_models
from mtn.config import load_config
from mtn.dispatcharr import Adapter
from mtn.playout import PlayoutServer
from mtn.service import apply_channels, playout_settings, preview_text, refresh_once, status_text
from mtn.state import Store
from test_service import fake_run, touch


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc).timestamp()


def movie(lib, name, year, genre, rating, extra=""):
    folder = lib / "Movies" / f"{name} ({year})"
    touch(folder / f"{name} ({year}).mkv")
    touch(folder / "movie.nfo", f"<movie><title>{name}</title><premiered>{year}-06-01</premiered>"
                                f"<genre>{genre}</genre><mpaa>{rating}</mpaa>{extra}</movie>")


def library(tmp_path):
    lib = tmp_path / "library"
    movie(lib, "Back to the Future", 1985, "Comedy", "PG", "<set><name>BTTF</name></set>")
    movie(lib, "Back to the Future Part II", 1989, "Comedy", "PG", "<set><name>BTTF</name></set>")
    movie(lib, "Aliens", 1986, "Horror", "R")
    movie(lib, "Elf", 2003, "Comedy", "PG", "<tag>christmas</tag>")
    movie(lib, "Up", 2009, "Animation", "PG")
    show = lib / "TV" / "Cheers"
    touch(show / "tvshow.nfo", "<tvshow><title>Cheers</title><premiered>1982-09-30</premiered>"
                               "<mpaa>TV-PG</mpaa><genre>Comedy</genre></tvshow>")
    for e in (1, 2, 3):
        touch(show / "Season 1" / f"Cheers - S01E0{e}.mkv")
    return lib


def setup(tmp_path, channels, tz="UTC"):
    lib = library(tmp_path)
    cfg, errs = load_config({"channels": channels, "time_zone": tz,
                             "library_folders": f"{lib / 'Movies'}\n{lib / 'TV'}"}, tmp_path / "data")
    assert errs == []
    return cfg, Store(cfg.state_dir), Adapter(fake_models())


LINES = """80s = smart: kind movies; decade 80s; order year
Family Night = smart: family; not genre Horror; order title
Sitcoms = smart: kind shows; genre Comedy; hidden
Movies = smart: kind movies; hidden
Christmas = smart: tag christmas; dates thanksgiving..newyear
Prime Time = schedule: daily 19:00-23:00 Sitcoms; else Movies"""


def test_preview_explains_each_kind(tmp_path):
    cfg, store, ad = setup(tmp_path, LINES)
    text = preview_text(cfg, [], store, ad, clock=lambda: utc(2026, 12, 22, 12))
    assert "80s would get channel 3100 in group 'Telecastarr', playing 3 video file(s) from your " \
           "library folders (year order)." in text
    assert "Family Night would get channel 3101" in text and "7 video file(s)" in text
    assert "Sitcoms is a pool for schedules, with 3 video file(s)" in text
    assert "It gets no channel of its own." in text
    assert "Christmas would get channel 3102" in text and "on the air now, until Fri Jan 1" in text
    assert "Prime Time would get channel 3103" in text and "plays Sitcoms, Movies" in text
    assert ad.m.Channel.objects.all().count() == 0


def test_smart_channels_pick_from_the_library(tmp_path):
    cfg, store, ad = setup(tmp_path, LINES)
    now = utc(2026, 12, 22, 12)
    done, problems = apply_channels(cfg, [], store, ad, clock=lambda: now)
    assert problems == []
    assert done == ["80s -> channel 3100", "Family Night -> channel 3101",
                    "Sitcoms is a pool for schedules (no channel of its own)",
                    "Movies is a pool for schedules (no channel of its own)",
                    "Christmas -> channel 3102", "Prime Time -> channel 3103"]
    assert sorted(c.channel_number for c in ad.m.Channel.objects.all()) == [3100, 3101, 3102, 3103]
    rep = refresh_once(cfg, store, ad, clock=lambda: now, run=fake_run())
    assert "Prime Time" not in rep.per_channel
    st = store.read()
    assert [i.title for i in st.channel("80s").items] == [
        "Back to the Future", "Aliens", "Back to the Future Part II"]
    fam = [i.title for i in st.channel("family-night").items]
    assert "Aliens" not in fam and fam == sorted(fam, key=str.lower)
    assert [i.title for i in st.channel("christmas").items] == ["Elf"]
    assert len(st.channel("sitcoms").items) == 3 and st.channel("sitcoms").dispatcharr == {}


def test_a_schedule_channel_plays_its_pools_and_has_a_guide(tmp_path):
    cfg, store, ad = setup(tmp_path, LINES)
    now = utc(2026, 12, 22, 19, 30)
    apply_channels(cfg, [], store, ad, clock=lambda: now)
    refresh_once(cfg, store, ad, clock=lambda: now, run=fake_run())
    st = store.read()
    prime = st.channel("prime-time")
    settings = playout_settings(cfg, st)
    for name in ("Cheers - S01E01.mkv", "Cheers - S01E02.mkv", "Cheers - S01E03.mkv"):
        assert (tmp_path / "library" / "TV" / "Cheers" / "Season 1" / name).exists()
    srv = PlayoutServer(lambda: st, lambda: settings, 0, tmp_path / ".playout", clock=lambda: now)
    cmd, err = srv.command_for(prime, settings, now, state=st)
    assert err is None and cmd[0] == "copy" and "Cheers - S01E01.mkv" in cmd[1]
    assert "Cheers" in status_text(cfg, store, clock=lambda: now)
    guide = (cfg.state_dir / "guide.xml").read_text()
    assert 'channel="3103"' in guide and "<title>Cheers</title>" in guide
    assert 'channel="3102"' in guide                      # Christmas is on the air in December
    # the pools have no guide of their own
    assert guide.count("<channel ") == 4


def test_holiday_channels_come_and_go_with_their_dates(tmp_path):
    cfg, store, ad = setup(tmp_path, "Christmas = smart: tag christmas; dates thanksgiving..newyear")
    jan = utc(2027, 1, 5, 12)
    done, problems = apply_channels(cfg, [], store, ad, clock=lambda: jan)
    assert done == ["Christmas is off the air until Thu Nov 25; channel 3100 is kept for it"]
    assert ad.m.Channel.objects.all().count() == 0
    refresh_once(cfg, store, ad, clock=lambda: jan, run=fake_run())
    assert "off the air until Thu Nov 25" in status_text(cfg, store, clock=lambda: jan)
    assert len(store.read().channel("christmas").items) == 1          # ready for its day
    thanksgiving = utc(2027, 11, 25, 12)
    rep = refresh_once(cfg, store, ad, clock=lambda: thanksgiving, run=fake_run())
    assert rep.per_channel["Christmas"].startswith("Christmas -> channel 3100")
    assert [c.channel_number for c in ad.m.Channel.objects.all()] == [3100]
    rep = refresh_once(cfg, store, ad, clock=lambda: utc(2028, 1, 2, 12), run=fake_run())
    assert "off the air until" in rep.per_channel["Christmas"]
    assert ad.m.Channel.objects.all().count() == 0
    assert store.read().channel("christmas").dispatcharr == {"number": 3100}


def test_smart_channels_need_library_folders(tmp_path):
    cfg, errs = load_config({"channels": "80s = smart: decade 80s"}, tmp_path / "data")
    store, ad = Store(cfg.state_dir), Adapter(fake_models())
    done, problems = apply_channels(cfg, errs, store, ad)
    assert done == [] and "no library folders are set yet" in problems[0]
    assert "no library folders are set yet" in preview_text(cfg, errs, store, ad)


def test_changing_a_smart_rule_starts_its_loop_over(tmp_path):
    cfg, store, ad = setup(tmp_path, "80s = smart: decade 80s")
    apply_channels(cfg, [], store, ad)
    refresh_once(cfg, store, ad, clock=lambda: 1000.0, run=fake_run())
    assert len(store.read().channel("80s").items) == 6
    cfg2, _ = load_config({"channels": "80s = smart: decade 80s; kind movies",
                           "library_folders": "\n".join(cfg.library_folders)}, tmp_path / "data")
    apply_channels(cfg2, [], store, ad)
    assert store.read().channel("80s").items == []
    refresh_once(cfg2, store, ad, clock=lambda: 2000.0, run=fake_run())
    assert len(store.read().channel("80s").items) == 3


def test_a_missing_library_folder_keeps_smart_channels_as_they_were(tmp_path):
    cfg, store, ad = setup(tmp_path, "80s = smart: decade 80s")
    apply_channels(cfg, [], store, ad)
    refresh_once(cfg, store, ad, clock=lambda: 1000.0, run=fake_run())
    import shutil
    shutil.rmtree(tmp_path / "library" / "TV")
    rep = refresh_once(cfg, store, ad, clock=lambda: 2000.0, run=fake_run())
    assert "still playing what it had" in rep.per_channel["80s"]
    assert len(store.read().channel("80s").items) == 6


def test_order_listed_plays_a_handpicked_list_in_its_order(tmp_path):
    lib = library(tmp_path)
    cheers2 = lib / "TV" / "Cheers" / "Season 1" / "Cheers - S01E02.mkv"
    line = (f"Picks = smart: in {lib}/Movies/Up (2009), {cheers2}, {lib}/Movies/Elf (2003), "
            f"{lib}/TV/Cheers; order listed")
    cfg, errs = load_config({"channels": line, "library_folders": f"{lib / 'Movies'}\n{lib / 'TV'}"},
                            tmp_path / "data")
    assert errs == []
    store, ad = Store(cfg.state_dir), Adapter(fake_models())
    now = utc(2026, 12, 22, 12)
    apply_channels(cfg, [], store, ad, clock=lambda: now)
    refresh_once(cfg, store, ad, clock=lambda: now, run=fake_run())
    got = [(i.title, i.sub_title) if i.sub_title else i.title
           for i in store.read().channel("picks").items]
    names = [Path(i.path).name for i in store.read().channel("picks").items]
    assert names == ["Up (2009).mkv", "Cheers - S01E02.mkv", "Elf (2003).mkv",
                     "Cheers - S01E01.mkv", "Cheers - S01E03.mkv"], got
    assert "Aliens" not in str(got)
