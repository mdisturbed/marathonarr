import json
import threading
import time
from types import SimpleNamespace

from fakes import fake_models
from mtn.config import ChannelSpec, load_config
from mtn.dispatcharr import Adapter
from mtn.schedule import now_playing
from mtn.service import (apply_channels, assign_numbers, preview_text, refresh_once, remove_all,
                         run_service, status_text)
from mtn.state import Store


def touch(path, text=""):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def fake_run(durations=None, fail=(), vaapi_ok=False):
    """Stands in for subprocess.run: ffprobe answers from file names, the VAAPI test as told."""
    durations = durations or {}
    calls = []

    def run(args, **kw):
        calls.append(args)
        if args[0] == "ffmpeg":
            return SimpleNamespace(returncode=0 if vaapi_ok else 1, stdout="", stderr="no VAAPI\n")
        target = args[-1]
        if any(f in target for f in fail):
            return SimpleNamespace(returncode=1, stdout="", stderr="moov atom not found\n")
        dur = next((d for k, d in durations.items() if k in target), 1800.0)
        return SimpleNamespace(returncode=0, stderr="", stdout=json.dumps({
            "format": {"duration": str(dur)},
            "streams": [{"codec_type": "video", "codec_name": "h264", "width": 1920, "height": 1080,
                         "pix_fmt": "yuv420p"},
                        {"codec_type": "audio", "codec_name": "eac3", "sample_rate": "48000", "channels": 6}]}))
    run.calls = calls
    return run


def library(tmp_path):
    show = tmp_path / "media" / "TV" / "Tulsa King (2022)"
    for s, e in ((1, 1), (1, 2), (1, 3)):
        touch(show / f"Season {s}" / f"Tulsa King - S{s:02d}E{e:02d}.mkv")
    touch(tmp_path / "media" / "archive" / "movies" / "His Girl Friday (1940).strm", "https://archive.org/download/h/h.mp4")
    return show


def setup(tmp_path, channels=None, **extra):
    show = library(tmp_path)
    channels = channels if channels is not None else f"Tulsa King = {show}\nArchive = {tmp_path / 'media' / 'archive'}"
    cfg, errs = load_config({"channels": channels, **extra}, tmp_path / "data")
    return cfg, errs, Store(cfg.state_dir), Adapter(fake_models())


def test_assign_numbers():
    specs = [ChannelSpec("a", "A", "folder", "/a", None), ChannelSpec("b", "B", "folder", "/b", 3100),
             ChannelSpec("c", "C", "folder", "/c", None)]
    assert assign_numbers(specs, 3100, {}) == {"a": 3101, "b": 3100, "c": 3102}
    assert assign_numbers(specs, 3100, {"a": 3107}) == {"a": 3107, "b": 3100, "c": 3101}


def test_preview_counts_files_and_changes_nothing(tmp_path):
    cfg, errs, store, ad = setup(tmp_path, channels=None)
    cfg2, errs2 = load_config({"channels": cfg_lines(tmp_path) + "\nGone = /nope"}, tmp_path / "data")
    text = preview_text(cfg2, errs2, store, ad)
    assert "Tulsa King would get channel 3100 in group 'Telecastarr', playing 3 video file(s)" in text
    assert "Archive would get channel 3101" in text and "0 video file(s) and 1 .strm file(s)" in text
    assert "PROBLEM: Gone: /nope is not a folder" in text and "Nothing was changed." in text
    assert ad.m.Channel.objects.all().count() == 0 and not cfg.state_dir.exists()


def cfg_lines(tmp_path):
    return (f"Tulsa King = {tmp_path / 'media' / 'TV' / 'Tulsa King (2022)'}\n"
            f"Archive = {tmp_path / 'media' / 'archive'}")


def test_apply_then_refresh_builds_the_loop_and_guide(tmp_path):
    cfg, errs, store, ad = setup(tmp_path)
    done, problems = apply_channels(cfg, errs, store, ad)
    assert done == ["Tulsa King -> channel 3100", "Archive -> channel 3101"] and problems == []
    run = fake_run({"S01E01": 3000.0, "S01E02": 3100.0, "S01E03": 3200.0, "archive.org": 5000.0})
    rep = refresh_once(cfg, store, ad, clock=lambda: 1000.0, run=run)
    assert rep.per_channel == {"Tulsa King": "3 item(s), 2.6 h, 3 measured",
                               "Archive": "1 item(s), 1.4 h, 1 measured"}
    st = store.read()
    tk = st.channel("tulsa-king")
    assert [(i.season, i.episode, i.duration) for i in tk.items] == [(1, 1, 3000.0), (1, 2, 3100.0), (1, 3, 3200.0)]
    assert tk.anchor == 1000.0 and tk.items[0].title == "Tulsa King"
    arch = st.channel("archive").items[0]
    assert (arch.kind, arch.path, arch.title, arch.year) == ("url", "https://archive.org/download/h/h.mp4", "His Girl Friday", 1940)
    assert any("-user_agent" in c for c in run.calls)
    assert st.encoder == "cpu" and "not in the container" in st.encoder_note
    guide = (cfg.state_dir / "guide.xml").read_text()
    assert 'channel="3100"' in guide and "<title>Tulsa King</title>" in guide
    assert ad.m.ProgramData.objects.all().count() > 3
    # a second refresh measures nothing new
    run2 = fake_run()
    rep2 = refresh_once(cfg, store, ad, clock=lambda: 2000.0, run=run2)
    assert "measured" not in rep2.per_channel["Tulsa King"]
    assert [c for c in run2.calls if c[0] == "ffprobe"] == []


def test_rescan_keeps_what_is_on_air(tmp_path):
    cfg, errs, store, ad = setup(tmp_path)
    apply_channels(cfg, errs, store, ad)
    refresh_once(cfg, store, ad, clock=lambda: 1000.0, run=fake_run())
    tk = store.read().channel("tulsa-king")
    assert now_playing(tk.items, tk.anchor, 1000.0 + 2000) == (1, 200.0)       # S01E02, 200 s in
    touch(tmp_path / "media" / "TV" / "Tulsa King (2022)" / "Season 1" / "Tulsa King - S01E00 - Prologue.mkv")
    refresh_once(cfg, store, ad, clock=lambda: 3000.0, run=fake_run())
    tk = store.read().channel("tulsa-king")
    assert [i.episode for i in tk.items] == [0, 1, 2, 3]
    idx, off = now_playing(tk.items, tk.anchor, 3000.0)
    assert tk.items[idx].episode == 2 and abs(off - 200.0) < 0.01


def test_unplayable_files_are_skipped_and_reported(tmp_path):
    cfg, errs, store, ad = setup(tmp_path)
    apply_channels(cfg, errs, store, ad)
    rep = refresh_once(cfg, store, ad, clock=lambda: 1000.0, run=fake_run(fail=("S01E02",)))
    assert "2 item(s)" in rep.per_channel["Tulsa King"] and "1 skipped" in rep.per_channel["Tulsa King"]
    assert "moov atom" in store.read().channel("tulsa-king").last_error


def test_folder_gone_keeps_playing_what_it_had(tmp_path):
    cfg, errs, store, ad = setup(tmp_path)
    apply_channels(cfg, errs, store, ad)
    refresh_once(cfg, store, ad, clock=lambda: 1000.0, run=fake_run())
    import shutil
    shutil.rmtree(tmp_path / "media" / "TV")
    rep = refresh_once(cfg, store, ad, clock=lambda: 2000.0, run=fake_run())
    assert "still playing what it had" in rep.per_channel["Tulsa King"]
    assert len(store.read().channel("tulsa-king").items) == 3


def test_apply_refuses_folders_the_container_cannot_see_and_number_clashes(tmp_path):
    cfg, errs, store, ad = setup(tmp_path, channels=f"Missing = /not/mapped\nTulsa King = {library(tmp_path)} = 5")
    ad.m.Channel.objects.create(name="ESPN", channel_number=5)
    done, problems = apply_channels(cfg, errs, store, ad)
    assert done == []
    assert "mapped into the Dispatcharr container" in problems[0] and "already used by 'ESPN'" in problems[1]


def test_taking_a_channel_off_the_list_removes_only_its_records(tmp_path):
    cfg, errs, store, ad = setup(tmp_path)
    apply_channels(cfg, errs, store, ad)
    cfg2, errs2 = load_config({"channels": f"Tulsa King = {library(tmp_path)}"}, tmp_path / "data")
    done, _ = apply_channels(cfg2, errs2, store, ad)
    assert "Archive removed (no longer in settings)" in done
    assert store.read().keys() == ["tulsa-king"] and ad.m.Channel.objects.all().count() == 1
    assert (tmp_path / "media" / "archive" / "movies" / "His Girl Friday (1940).strm").exists()


def test_status_and_remove(tmp_path):
    cfg, errs, store, ad = setup(tmp_path)
    assert "Not set up yet" in status_text(cfg, store)
    apply_channels(cfg, errs, store, ad)
    refresh_once(cfg, store, ad, clock=lambda: 1000.0, run=fake_run())
    text = status_text(cfg, store, clock=lambda: 1060.0)
    assert "Tulsa King, channel 3100: 3 item(s), 1.5 h loop" in text
    assert "on now: Tulsa King" in text and "Converting with: processor" in text
    assert "3 item(s), 1.5 h loop, joined as is" in text          # every episode matches
    assert "Archive, channel 3101: 1 item(s), 0.5 h loop, played as is;" in text
    msg = remove_all(cfg, store, ad)
    assert "Removed 2 channel(s)" in msg and "media folders were not touched" in msg
    assert ad.m.Channel.objects.all().count() == 0 and not (cfg.state_dir / "state.json").exists()
    assert (tmp_path / "media" / "TV" / "Tulsa King (2022)" / "Season 1" / "Tulsa King - S01E01.mkv").exists()


def test_service_serves_and_queues_rescans(tmp_path):
    cfg, errs, store, ad = setup(tmp_path)
    apply_channels(cfg, errs, store, ad)
    refresh_once(cfg, store, ad, clock=lambda: 1000.0, run=fake_run())
    stop, queued, bound = threading.Event(), [], {}
    settings = {"channels": cfg_lines(tmp_path), "port": 0}
    t = threading.Thread(target=run_service, kwargs=dict(
        stop_event=stop, get_settings=lambda: settings, dispatch=lambda a, p: queued.append(a),
        log=lambda m: None, data_dir=tmp_path / "data", first_refresh_after=0, poll=0.05,
        on_bound=lambda s: bound.setdefault("srv", s)), daemon=True)
    t.start()
    try:
        deadline = time.time() + 5
        while not queued and time.time() < deadline:
            time.sleep(0.05)
        assert queued == ["refresh"] and bound["srv"].port
    finally:
        stop.set()
        t.join(5)
    assert not t.is_alive()


def test_playout_settings_follow_the_check_but_processor_only_wins_at_once(tmp_path):
    from mtn.service import playout_settings
    from mtn.state import State
    st = State(tmp_path / "s.json")
    st.encoder = "vaapi"
    auto, _ = load_config({"height": "720"}, tmp_path)
    cpu, _ = load_config({"encoder": "cpu"}, tmp_path)
    assert playout_settings(auto, st)["encoder"] == "vaapi" and playout_settings(auto, st)["height"] == 720
    assert playout_settings(cpu, st)["encoder"] == "cpu"
    assert playout_settings(auto, State(tmp_path / "n.json"))["encoder"] == "cpu"


def tvmaze(images=None, known=True):
    """A stand-in for TVmaze's API."""
    calls = []
    imgs = images if images is not None else [
        {"type": "poster", "main": True,
         "resolutions": {"original": {"url": "https://static.tvmaze.com/p.jpg"}}},
        {"type": "typography", "main": False,
         "resolutions": {"original": {"url": "https://static.tvmaze.com/logo.png"}}}]

    def fetch(url):
        calls.append(url)
        if "/images" in url:
            return imgs
        if not known:
            return None
        return {"id": 63194, "name": "Tulsa King", "image": {"original": "https://static.tvmaze.com/p.jpg"}}
    fetch.calls = calls
    return fetch


def test_show_channels_get_their_logo_from_tvmaze(tmp_path):
    cfg, errs, store, ad = setup(tmp_path)
    touch(tmp_path / "media" / "TV" / "Tulsa King (2022)" / "tvshow.nfo",
          '<tvshow><title>Tulsa King</title><uniqueid type="tvdb">407804</uniqueid></tvshow>')
    apply_channels(cfg, errs, store, ad)
    fetch = tvmaze()
    refresh_once(cfg, store, ad, clock=lambda: 1000.0, run=fake_run(), logo_fetch=fetch)
    assert fetch.calls[0].endswith("/lookup/shows?thetvdb=407804")   # the nfo's id, not a search
    ch = ad.m.Channel.objects.filter(channel_number=3100).first()
    assert ch.logo.url == "https://static.tvmaze.com/logo.png"            # title art beats the poster
    assert ad.m.Channel.objects.filter(channel_number=3101).first().__dict__.get("logo") is None
    assert "logo from TVmaze (Tulsa King)" in status_text(cfg, store, clock=lambda: 1000.0)
    # a second scan asks nothing again
    refresh_once(cfg, store, ad, clock=lambda: 2000.0, run=fake_run(), logo_fetch=fetch)
    assert len(fetch.calls) == 2
    # a logo picked by hand in Dispatcharr stays
    mine = ad.m.Logo.objects.create(name="mine", url="https://example.org/mine.png")
    ch.logo = mine
    store_cs = store.read().channel("tulsa-king")
    assert ad.set_logo(store_cs, "https://static.tvmaze.com/logo.png") is None
    assert ch.logo is mine


def test_a_logo_on_the_line_wins_and_unknown_shows_are_said(tmp_path):
    show = library(tmp_path)
    cfg, errs = load_config({"channels": f"Tulsa King = {show}; logo https://example.org/tk.png"},
                            tmp_path / "data")
    store, ad = Store(cfg.state_dir), Adapter(fake_models())
    apply_channels(cfg, errs, store, ad)
    fetch = tvmaze(known=False)
    refresh_once(cfg, store, ad, clock=lambda: 1000.0, run=fake_run(), logo_fetch=fetch)
    assert fetch.calls == [] and ad.m.Channel.objects.all().first().logo.url == "https://example.org/tk.png"
    cfg2, _ = load_config({"channels": f"Tulsa King = {show}"}, tmp_path / "data")
    refresh_once(cfg2, store, ad, clock=lambda: 2000.0, run=fake_run(), logo_fetch=fetch)
    assert "no logo: TVmaze doesn't know a show called 'Tulsa King'" in status_text(cfg2, store, clock=lambda: 2000.0)


def test_logo_pick_order_matches_what_tvmaze_has_for_tulsa_king():
    from mtn.logos import pick_image
    # TVmaze lists posters, backgrounds and one banner for Tulsa King (checked Dec 24, 2026)
    imgs = [{"type": "poster", "main": True, "resolutions": {
                "original": {"url": "https://static.tvmaze.com/uploads/images/original_untouched/646/1615902.jpg"},
                "medium": {"url": "https://static.tvmaze.com/uploads/images/medium_portrait/646/1615902.jpg"}}},
            {"type": "background", "main": False, "resolutions": {
                "original": {"url": "https://static.tvmaze.com/uploads/images/original_untouched/442/1105152.jpg"}}},
            {"type": "banner", "main": False, "resolutions": {
                "original": {"url": "https://static.tvmaze.com/uploads/images/original_untouched/595/1489668.jpg"}}}]
    assert pick_image(imgs, {}) == "https://static.tvmaze.com/uploads/images/original_untouched/595/1489668.jpg"
    assert pick_image(imgs[:2], {}).endswith("medium_portrait/646/1615902.jpg")
    assert pick_image([{"type": "poster", "main": True, "resolutions": {
        "original": {"url": "https://evil.example/x.jpg"}}}], {}) is None      # TVmaze's own host only


def test_an_unreachable_tvmaze_is_tried_again_next_scan(tmp_path):
    cfg, errs, store, ad = setup(tmp_path)
    apply_channels(cfg, errs, store, ad)

    def down(url):
        raise OSError("network is unreachable")
    refresh_once(cfg, store, ad, clock=lambda: 1000.0, run=fake_run(), logo_fetch=down)
    assert "no logo: TVmaze could not be reached (network is unreachable)" in \
        status_text(cfg, store, clock=lambda: 1000.0)
    fetch = tvmaze()
    refresh_once(cfg, store, ad, clock=lambda: 2000.0, run=fake_run(), logo_fetch=fetch)
    assert ad.m.Channel.objects.filter(channel_number=3100).first().logo.url.endswith("logo.png")
