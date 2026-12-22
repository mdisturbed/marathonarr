from mtn.schedule import Item, now_playing, programmes, reanchor

A = Item("a", "A", "", 100, "a.ts")
B = Item("b", "B", "", 50, "b.ts")
C = Item("c", "C", "", 150, "c.ts")


def test_now_playing_wraps_the_loop():
    assert now_playing([A, B, C], anchor=1000, now=1000) == (0, 0.0)
    assert now_playing([A, B, C], anchor=1000, now=1120) == (1, 20.0)
    assert now_playing([A, B, C], anchor=1000, now=1000 + 300 + 260) == (2, 110.0)


def test_now_before_anchor_still_lands_inside_the_loop():
    assert now_playing([A, B, C], anchor=1000, now=990) == (2, 140.0)


def test_programmes_cover_window_without_gaps():
    progs = programmes([A, B, C], anchor=1000, start=1120, end=1500)
    assert [(s, e, i.video_id) for s, e, i in progs] == [
        (1100, 1150, "b"), (1150, 1300, "c"), (1300, 1400, "a"), (1400, 1450, "b"), (1450, 1600, "c")]


def test_reanchor_keeps_current_video_and_offset():
    N = Item("n", "N", "", 80, "n.ts")
    new = [A, B, N, C]
    anchor2 = reanchor(new, current_id="b", offset=20.0, now=1120)
    assert now_playing(new, anchor2, 1120) == (1, 20.0)
    assert now_playing(new, anchor2, 1150) == (2, 0.0)


def test_empty_and_single():
    assert now_playing([], 0, 5) is None
    assert programmes([], 0, 0, 10) == []
    assert now_playing([A], 0, 250) == (0, 50.0)


def test_zero_length_items_cannot_hang_the_guide():
    Z = Item("z", "Z", "", 0, "z.ts")
    assert now_playing([Z], 0, 5) is None
    assert programmes([Z], 0, 0, 10) == []
    assert [i.video_id for _, _, i in programmes([Z, A], 0, 0, 150)] == ["a", "a"]


def test_new_item_fields_have_defaults_so_old_style_items_still_work():
    it = Item("x", "X", "", 10, "/m/x.mkv")
    assert (it.kind, it.sub_title, it.season, it.episode, it.has_audio) == ("file", "", None, None, True)


# -- schedule channels ------------------------------------------------------------------------

from datetime import datetime, timezone                                    # noqa: E402

from mtn.rules import parse_target                                         # noqa: E402
from mtn.schedule import day_segments, scheduled_programmes                # noqa: E402


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc).timestamp()


def pool(name, minutes, n=4):
    return [Item(f"{name}{i}", f"{name} {i}", "", minutes * 60.0, f"/m/{name}{i}.mkv") for i in range(n)]


SAT = parse_target("schedule: Sat 07:00-12:00 Cartoons; daily 19:00-23:00 Sitcoms; "
                   "daily 23:00-02:00 Movies; else Sitcoms").schedule


def test_day_segments_for_a_saturday():
    segs = day_segments(SAT.blocks, SAT.default, 5, 300)
    assert segs == [(0, 120, "sitcoms"), (120, 420, "cartoons"), (420, 1080, "sitcoms"),
                    (1080, 1260, "movies"), (1260, 1440, "sitcoms")]
    # 23:00-02:00 crosses midnight but not 05:00, so it stays whole; the rest is the default.


def test_early_morning_blocks_count_on_their_calendar_day():
    s = parse_target("schedule: Sat 01:00-03:00 Late; else Day").schedule
    assert day_segments(s.blocks, s.default, 4, 300) == [(0, 1200, "day"), (1200, 1320, "late"),
                                                         (1320, 1440, "day")]   # Friday's day
    assert day_segments(s.blocks, s.default, 5, 300) == [(0, 1440, "day")]


def test_blocks_play_whole_items_and_overruns_carry_on():
    pools = {"cartoons": (pool("c", 25), 0.0), "sitcoms": (pool("s", 30), 0.0),
             "movies": (pool("m", 100), 0.0)}
    start = utc(2026, 12, 26, 7, 0)                          # a Saturday
    progs = scheduled_programmes(SAT.blocks, SAT.default, pools, "UTC", 300, start, start + 6 * 3600)
    assert progs[0][0] <= start < progs[0][1]
    for a, b in zip(progs, progs[1:]):
        assert a[1] == b[0]                                  # no gaps, no overlaps
    cartoons = [p for p in progs if p[2].video_id.startswith("c")]
    assert cartoons and all(p[1] - p[0] == 25 * 60 for p in cartoons)
    assert cartoons[0][0] >= utc(2026, 12, 26, 7, 0)
    last_cartoon = cartoons[-1]
    assert last_cartoon[0] < utc(2026, 12, 26, 12, 0) <= last_cartoon[1]   # overran noon a little
    after = next(p for p in progs if p[0] >= last_cartoon[1])
    assert after[2].video_id.startswith("s")


def test_the_broadcast_day_ends_on_time():
    pools = {"cartoons": (pool("c", 25), 0.0), "sitcoms": (pool("s", 30), 0.0),
             "movies": (pool("m", 100), 0.0)}
    start = utc(2026, 12, 27, 1, 0)
    progs = scheduled_programmes(SAT.blocks, SAT.default, pools, "UTC", 300, start, start + 6 * 3600)
    five = utc(2026, 12, 27, 5, 0)
    assert any(p[1] == five for p in progs) and any(p[0] == five for p in progs)


def test_a_pool_with_nothing_falls_back_to_the_default():
    pools = {"sitcoms": (pool("s", 30), 0.0)}
    start = utc(2026, 12, 26, 8, 0)
    progs = scheduled_programmes(SAT.blocks, SAT.default, pools, "UTC", 300, start, start + 3600)
    assert progs and all(p[2].video_id.startswith("s") for p in progs)


def test_time_zone_moves_the_blocks():
    s = parse_target("schedule: daily 19:00-20:00 Evening; else Day").schedule
    pools = {"evening": (pool("e", 60, 1), 0.0), "day": (pool("d", 60, 1), 0.0)}
    start = utc(2026, 12, 22, 0, 0)
    progs = scheduled_programmes(s.blocks, s.default, pools, "America/New_York", 300, start, start + 3600)
    assert progs[0][2].video_id == "e0"                      # 00:00 UTC is 19:00 in New York
