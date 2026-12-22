import xml.etree.ElementTree as ET
from datetime import datetime, timezone

import pytest

from fakes import fake_models
from mtn.dispatcharr import EPG_SOURCE_NAME, Adapter, AdapterError
from mtn.guide import write_guide_file
from mtn.schedule import Item
from mtn.state import ChannelState


def cs(key="tulsa-king", name="Tulsa King"):
    return ChannelState(key=key, name=name, target="/library/TV/Tulsa King")


def utc(t):
    return datetime.fromtimestamp(t, timezone.utc)


def test_ensure_channel_creates_everything_once(tmp_path):
    guide = tmp_path / "guide.xml"
    m = fake_models()
    ids = Adapter(m).ensure_channel(cs(), 3100, "Marathonarr", 8800, guide)
    ch = m.Channel.objects.filter(id=ids["channel_id"]).first()
    st = m.Stream.objects.filter(id=ids["stream_id"]).first()
    assert (ch.name, ch.channel_number, ch.channel_group.name) == ("Tulsa King", 3100, "Marathonarr")
    assert st.url == "http://127.0.0.1:8800/ch/tulsa-king"
    assert st.custom_properties == {"marathonarr": {"key": "tulsa-king"}}
    assert st.stream_profile_id == m.StreamProfile.objects.filter(name="Proxy").first().id
    src = m.EPGSource.objects.first()
    assert (src.name, src.source_type, src.file_path, src.refresh_interval) == \
        (EPG_SOURCE_NAME, "xmltv", str(guide), 6)
    assert ET.parse(guide).getroot().tag == "tv"
    assert ch.tvg_id == "3100" and ch.epg_data.tvg_id == "3100"
    assert m.Logo.objects.rows == []


def test_ensure_again_updates_in_place_and_profiles_are_switched_on(tmp_path):
    m = fake_models()
    m.ChannelProfile.objects.create(name="Family")
    a, c = Adapter(m), cs()
    c.dispatcharr = a.ensure_channel(c, 3100, "Marathonarr", 8800, tmp_path / "g.xml")
    c.name = "Tulsa King (all seasons)"
    a.ensure_channel(c, 3105, "Library", 8801, tmp_path / "g.xml")
    assert m.Channel.objects.all().count() == 1 and m.Stream.objects.all().count() == 1
    ch = m.Channel.objects.first()
    assert (ch.name, ch.channel_number, ch.channel_group.name) == ("Tulsa King (all seasons)", 3105, "Library")
    assert [(r.channel_profile.name, r.enabled) for r in m.ChannelProfileMembership.objects.all()] == [("Family", True)]


def test_no_proxy_profile_is_a_clear_error(tmp_path):
    with pytest.raises(AdapterError):
        Adapter(fake_models(with_proxy=False)).ensure_channel(cs(), 3100, "M", 8800, tmp_path / "g.xml")


def test_write_guide_adds_episode_titles(tmp_path):
    m = fake_models()
    a, c = Adapter(m), cs()
    c.dispatcharr = a.ensure_channel(c, 3100, "M", 8800, tmp_path / "g.xml")
    ep = Item("1", "Tulsa King", "Dwight goes west.", 3000, "/x", sub_title="Go West, Old Man", season=1, episode=1)
    film = Item("2", "The General", "", 4500, "/y", year=1926)
    n = a.write_guide(c, [(900.0, 3900.0, ep), (3900.0, 8400.0, film), (0.0, 500.0, film)], now=1000.0)
    rows = sorted(m.ProgramData.objects.all(), key=lambda r: r.start_time)
    assert n == 2
    assert (rows[0].title, rows[0].sub_title, rows[0].description) == ("Tulsa King", "Go West, Old Man", "Dwight goes west.")
    assert rows[1].title == "The General" and not hasattr(rows[1], "sub_title")
    assert rows[0].start_time == utc(900)


def test_remove_channel_leaves_other_channels(tmp_path):
    m = fake_models()
    a, c = Adapter(m), cs()
    c.dispatcharr = a.ensure_channel(c, 3100, "M", 8800, tmp_path / "g.xml")
    bystander = m.Channel.objects.create(name="ESPN", channel_number=5)
    a.remove_channel(c.dispatcharr)
    a.remove_channel(c.dispatcharr)
    a.remove_epg_source_if_empty()
    assert m.Channel.objects.rows == [bystander] and m.EPGSource.objects.rows == []


def test_number_clashes_ignore_owned_channels():
    m = fake_models()
    mine = m.Channel.objects.create(name="Mine", channel_number=3100)
    m.Channel.objects.create(name="ESPN", channel_number=3101.0)
    assert Adapter(m).number_clashes([3100, 3101, 3102], {mine.id}) == {3101: "ESPN"}


def test_guide_file_has_episode_numbers_and_escapes(tmp_path):
    ep = Item("1", "Tulsa King", "Bodies & <guns>", 60, "/x", sub_title="Pilot", season=1, episode=2)
    film = Item("2", "The General", "", 60, "/y", year=1926)
    special = Item("3", "Show", "", 60, "/z", season=0, episode=1)
    write_guide_file(tmp_path / "g.xml", [("3100", "Tulsa & Co", [(0, 60, ep), (60, 120, film), (120, 180, special)])])
    root = ET.parse(tmp_path / "g.xml").getroot()
    assert root.get("generator-info-name") == "Marathonarr"
    assert root.find("channel/display-name").text == "Tulsa & Co"
    progs = root.findall("programme")
    assert progs[0].find("sub-title").text == "Pilot" and progs[0].find("desc").text == "Bodies & <guns>"
    nums = {e.get("system"): e.text for e in progs[0].findall("episode-num")}
    assert nums == {"xmltv_ns": "0.1.", "onscreen": "S01E02"}
    assert progs[1].find("date").text == "1926" and progs[1].find("category").text == "Movie"
    assert {e.get("system"): e.text for e in progs[2].findall("episode-num")}["xmltv_ns"] == ".0."
